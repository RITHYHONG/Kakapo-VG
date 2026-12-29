"""Single-model-resident ONNX Runtime visual embedder with CoreML/DirectML/CPU fallback."""

from __future__ import annotations

import contextlib
import gc
import hashlib
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from PIL import Image

from kakapo_vg_engine.config import RESOURCE_PROFILES
from kakapo_vg_engine.contracts.schemas import ProcessingProfile
from kakapo_vg_engine.media.hashing import OperationCancelledError
from kakapo_vg_engine.security.paths import (
    ensure_confined_artifact_dir,
    resolve_confined_artifact_path,
)
from kakapo_vg_engine.vision.model_manager import compute_sha256_file

CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
SIGLIP_MEAN = np.array([0.5, 0.5, 0.5], dtype=np.float32)
SIGLIP_STD = np.array([0.5, 0.5, 0.5], dtype=np.float32)


class EmbeddingError(RuntimeError):
    """Sanitized operational error raised during local ONNX visual inference."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class ComputedFrameEmbedding:
    frame_id: str
    model_version_id: str
    vector_key: int
    embedding_dim: int
    dtype: str
    storage_relative_path: str
    storage_offset_bytes: int
    l2_norm: float


@dataclass(frozen=True)
class EmbeddingBatchResult:
    embeddings: list[ComputedFrameEmbedding]
    model_version_id: str
    embedding_dim: int
    active_provider: str
    storage_relative_path: str


def deterministic_vector_key(frame_id: str, model_version_id: str) -> int:
    """Derive a deterministic positive 63-bit integer key compatible with SQLite & USearch."""
    digest = hashlib.sha256(f"{frame_id}:{model_version_id}".encode()).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=False) & 0x7FFFFFFFFFFFFFFF


def _resize_shortest_center_crop(image: Image.Image, target_size: int) -> Image.Image:
    w, h = image.size
    if w <= 0 or h <= 0:
        raise ValueError("Frame image has invalid dimensions.")
    scale = target_size / float(min(w, h))
    new_w = max(target_size, int(round(w * scale)))
    new_h = max(target_size, int(round(h * scale)))
    resized = image.resize((new_w, new_h), Image.Resampling.BICUBIC)
    left = max(0, (new_w - target_size) // 2)
    top = max(0, (new_h - target_size) // 2)
    return resized.crop((left, top, left + target_size, top + target_size))


def preprocess_pil_image_for_vision(
    image: Image.Image,
    *,
    preprocess_profile: str,
    target_size: int = 224,
    layout: str = "NCHW",
) -> NDArray[np.float32]:
    """Preprocess an in-memory PIL image into a normalized float32 vision tensor."""
    rgb = image.convert("RGB")
    if preprocess_profile == "clip":
        cropped = _resize_shortest_center_crop(rgb, target_size)
        mean, std = CLIP_MEAN, CLIP_STD
    else:
        cropped = rgb.resize((target_size, target_size), Image.Resampling.BICUBIC)
        mean, std = SIGLIP_MEAN, SIGLIP_STD

    arr = np.asarray(cropped, dtype=np.float32) / 255.0
    arr = (arr - mean) / std
    if layout == "NCHW":
        arr = np.transpose(arr, (2, 0, 1))
    return np.ascontiguousarray(arr, dtype=np.float32)


def preprocess_image_for_vision(
    image_path: Path,
    *,
    preprocess_profile: str,
    target_size: int = 224,
    layout: str = "NCHW",
) -> NDArray[np.float32]:
    """Preprocess an RGB image file into a float32 tensor matching CLIP or SigLIP normalization."""
    with Image.open(image_path) as img:
        return preprocess_pil_image_for_vision(
            img,
            preprocess_profile=preprocess_profile,
            target_size=target_size,
            layout=layout,
        )


def _select_providers(
    *,
    available_providers: list[str],
    hardware_acceleration: str,
    allow_hardware_acceleration: bool,
    cache_dir: Path,
) -> list[str | tuple[str, dict[str, Any]]]:
    accel = (hardware_acceleration or "auto").lower()
    if accel == "cpu" or (accel == "auto" and not allow_hardware_acceleration):
        return ["CPUExecutionProvider"]

    selected: list[str | tuple[str, dict[str, Any]]] = []
    if accel in {"auto", "coreml"} and "CoreMLExecutionProvider" in available_providers:
        cache_dir.mkdir(parents=True, exist_ok=True)
        selected.append(
            (
                "CoreMLExecutionProvider",
                {
                    "ModelFormat": "MLProgram",
                    "ModelCacheDirectory": str(cache_dir),
                },
            )
        )
    elif accel in {"auto", "directml"} and "DmlExecutionProvider" in available_providers:
        selected.append("DmlExecutionProvider")

    selected.append("CPUExecutionProvider")
    return selected


def _inspect_io(session: Any) -> tuple[str, str, int, np.dtype[Any], str]:
    """Inspect ONNX model input/output metadata dynamically for CLIP, SigLIP, and custom graphs."""
    inputs = session.get_inputs()
    if not inputs:
        raise EmbeddingError("INVALID_ONNX_MODEL", "ONNX model exposes no input tensors.")
    inp = inputs[0]
    input_name = str(inp.name)
    shape = list(inp.shape)
    layout = "NCHW"
    target_size = 224
    if len(shape) == 4:
        if shape[-1] == 3:
            layout = "NHWC"
            if isinstance(shape[1], int) and shape[1] > 0:
                target_size = int(shape[1])
        else:
            layout = "NCHW"
            if isinstance(shape[2], int) and shape[2] > 0:
                target_size = int(shape[2])

    inp_type = str(inp.type)
    input_dtype: np.dtype[Any] = (
        np.dtype(np.float16) if "float16" in inp_type else np.dtype(np.float32)
    )

    outputs = session.get_outputs()
    if not outputs:
        raise EmbeddingError("INVALID_ONNX_MODEL", "ONNX model exposes no output tensors.")
    preferred_names = ("image_embeds", "pooler_output", "embedding", "embeddings")
    output_name = str(outputs[0].name)
    for out in outputs:
        if str(out.name) in preferred_names:
            output_name = str(out.name)
            break
    else:
        for out in outputs:
            if len(out.shape) == 2:
                output_name = str(out.name)
                break

    return input_name, layout, target_size, input_dtype, output_name


class OnnxVisualEmbedder:
    """Thread-safe single-model-resident ONNX Runtime visual inference manager."""

    def __init__(self, *, models_dir: Path, artifacts_dir: Path) -> None:
        self._models_dir = models_dir
        self._artifacts_dir = artifacts_dir
        self._lock = threading.Lock()
        self._loaded_version_id: str | None = None
        self._loaded_accel_key: tuple[str, bool, int | None] | None = None
        self._session: Any = None
        self._active_provider: str = "CPUExecutionProvider"
        self._input_name: str = ""
        self._input_layout: str = "NCHW"
        self._input_size: int = 224
        self._input_dtype: np.dtype[Any] = np.dtype(np.float32)
        self._output_name: str = ""

    def unload(self, model_version_id: str | None = None) -> None:
        """Evict the resident ONNX session to reclaim RAM or before uninstalling weights."""
        with self._lock:
            if model_version_id is not None and self._loaded_version_id != model_version_id:
                return
            self._session = None
            self._loaded_version_id = None
            self._loaded_accel_key = None
        gc.collect()

    def _ensure_session(
        self,
        *,
        model_version_id: str,
        onnx_path: Path,
        expected_sha256: str,
        hardware_acceleration: str,
        allow_hardware_acceleration: bool,
        max_cpu_threads: int | None,
    ) -> None:
        accel_key = (hardware_acceleration, allow_hardware_acceleration, max_cpu_threads)
        if (
            self._session is not None
            and self._loaded_version_id == model_version_id
            and self._loaded_accel_key == accel_key
        ):
            return

        # Evict any prior session before loading new weights (8 GB RAM protection)
        self._session = None
        self._loaded_version_id = None
        self._loaded_accel_key = None
        gc.collect()

        if not onnx_path.is_file():
            raise EmbeddingError(
                "MODEL_NOT_INSTALLED",
                "Selected visual model file is missing from local storage.",
                retryable=False,
            )

        actual_sha256 = compute_sha256_file(onnx_path)
        if actual_sha256.lower() != expected_sha256.lower():
            raise EmbeddingError(
                "MODEL_CHECKSUM_MISMATCH",
                "Local model file failed SHA-256 verification. Re-download or re-import weights.",
                retryable=False,
            )

        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise EmbeddingError(
                "ONNXRUNTIME_UNAVAILABLE",
                "ONNX Runtime is not installed in the local processing environment.",
                retryable=False,
            ) from exc

        with contextlib.suppress(Exception):
            ort.disable_telemetry_events()
            ort.set_default_logger_severity(3)

        sess_opts = ort.SessionOptions()
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        if max_cpu_threads is not None and max_cpu_threads > 0:
            sess_opts.intra_op_num_threads = int(max_cpu_threads)
            sess_opts.inter_op_num_threads = 1

        available = list(ort.get_available_providers())
        cache_dir = self._models_dir / "cache" / model_version_id
        providers = _select_providers(
            available_providers=available,
            hardware_acceleration=hardware_acceleration,
            allow_hardware_acceleration=allow_hardware_acceleration,
            cache_dir=cache_dir,
        )

        try:
            session = ort.InferenceSession(
                str(onnx_path),
                sess_options=sess_opts,
                providers=providers,
            )
        except Exception:  # noqa: BLE001
            # Mandatory CPU fallback whenever an accelerator rejects a quantized op
            try:
                session = ort.InferenceSession(
                    str(onnx_path),
                    sess_options=sess_opts,
                    providers=["CPUExecutionProvider"],
                )
            except Exception as cpu_exc:  # noqa: BLE001
                raise EmbeddingError(
                    "MODEL_LOAD_FAILED",
                    "Failed to load local ONNX vision model on CPU fallback.",
                    retryable=False,
                ) from cpu_exc

        input_name, layout, target_size, input_dtype, output_name = _inspect_io(session)
        active_providers = list(session.get_providers())

        self._session = session
        self._loaded_version_id = model_version_id
        self._loaded_accel_key = accel_key
        self._active_provider = (
            active_providers[0] if active_providers else "CPUExecutionProvider"
        )
        self._input_name = input_name
        self._input_layout = layout
        self._input_size = target_size
        self._input_dtype = input_dtype
        self._output_name = output_name

    def embed_video_frames(
        self,
        *,
        video_id: str,
        frame_entries: list[tuple[str, Path]],
        model_version_id: str,
        onnx_path: Path,
        expected_sha256: str,
        preprocess_profile: str,
        profile: ProcessingProfile,
        hardware_acceleration: str = "auto",
        max_cpu_threads: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
        progress_callback: Callable[[float], None] | None = None,
    ) -> EmbeddingBatchResult:
        """Generate unit-normalized float32 embeddings in micro-batches and write atomic .bin."""
        if not frame_entries:
            raise EmbeddingError(
                "NO_FRAMES_AVAILABLE",
                "Extract keyframes before generating visual embeddings.",
                retryable=False,
            )

        limits = RESOURCE_PROFILES[profile.value]
        batch_size = max(1, limits.batch_size)
        total = len(frame_entries)

        with self._lock:
            self._ensure_session(
                model_version_id=model_version_id,
                onnx_path=onnx_path,
                expected_sha256=expected_sha256,
                hardware_acceleration=hardware_acceleration,
                allow_hardware_acceleration=limits.allow_hardware_acceleration,
                max_cpu_threads=max_cpu_threads,
            )
            assert self._session is not None

            vectors_list: list[NDArray[np.float32]] = []
            norms_list: list[float] = []
            embedding_dim: int | None = None

            for start in range(0, total, batch_size):
                if cancel_check is not None and cancel_check():
                    raise OperationCancelledError("Visual embedding generation cancelled by user.")

                batch_slice = frame_entries[start : start + batch_size]
                tensors = [
                    preprocess_image_for_vision(
                        img_path,
                        preprocess_profile=preprocess_profile,
                        target_size=self._input_size,
                        layout=self._input_layout,
                    )
                    for _, img_path in batch_slice
                ]
                batch_array = np.stack(tensors, axis=0)
                if self._input_dtype == np.dtype(np.float16):
                    batch_input: NDArray[Any] = batch_array.astype(np.float16)
                else:
                    batch_input = batch_array

                outputs = self._session.run(
                    [self._output_name],
                    {self._input_name: batch_input},
                )
                raw_out = np.asarray(outputs[0], dtype=np.float32)
                if raw_out.ndim == 3:
                    raw_out = raw_out.mean(axis=1)
                elif raw_out.ndim == 1:
                    raw_out = raw_out[None, :]
                elif raw_out.ndim != 2:
                    raise EmbeddingError(
                        "INVALID_ONNX_OUTPUT",
                        f"Unsupported visual embedding tensor rank: {raw_out.ndim}.",
                    )

                if embedding_dim is None:
                    embedding_dim = int(raw_out.shape[1])

                norms = np.linalg.norm(raw_out, axis=1)
                safe_norms = np.where(norms > 1e-12, norms, 1.0)
                normalized = raw_out / safe_norms[:, None]
                normalized = np.nan_to_num(normalized, nan=0.0, posinf=0.0, neginf=0.0)

                vectors_list.append(np.ascontiguousarray(normalized, dtype="<f4"))
                norms_list.extend(float(v) for v in norms)

                if progress_callback is not None:
                    done = min(total, start + len(batch_slice))
                    progress_callback((done / total) * 100.0)

            assert embedding_dim is not None
            matrix = np.concatenate(vectors_list, axis=0)
            active_provider = self._active_provider

        # Persist unit-normalized float32 embeddings atomically outside SQLite
        target_dir = ensure_confined_artifact_dir(self._artifacts_dir, "embeddings", video_id)
        bin_filename = f"{model_version_id}.bin"
        bin_path = target_dir / bin_filename
        temp_bin = target_dir / f".{model_version_id}.bin.tmp"
        rel_path = f"embeddings/{video_id}/{bin_filename}"

        try:
            temp_bin.write_bytes(np.ascontiguousarray(matrix, dtype="<f4").tobytes())
            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(temp_bin, 0o600)
            os.replace(temp_bin, bin_path)
        except OSError as exc:
            with contextlib.suppress(OSError):
                temp_bin.unlink(missing_ok=True)
            raise EmbeddingError(
                "EMBEDDING_STORAGE_ERROR",
                "Failed to persist binary embedding matrix locally.",
                retryable=True,
            ) from exc

        row_stride = embedding_dim * 4
        records = [
            ComputedFrameEmbedding(
                frame_id=frame_id,
                model_version_id=model_version_id,
                vector_key=deterministic_vector_key(frame_id, model_version_id),
                embedding_dim=embedding_dim,
                dtype="float32",
                storage_relative_path=rel_path,
                storage_offset_bytes=idx * row_stride,
                l2_norm=round(norms_list[idx], 6),
            )
            for idx, (frame_id, _) in enumerate(frame_entries)
        ]

        del matrix
        del vectors_list
        gc.collect()

        return EmbeddingBatchResult(
            embeddings=records,
            model_version_id=model_version_id,
            embedding_dim=embedding_dim,
            active_provider=active_provider,
            storage_relative_path=rel_path,
        )

    def embed_in_memory_images(
        self,
        *,
        images: list[Image.Image],
        model_version_id: str,
        onnx_path: Path,
        expected_sha256: str,
        preprocess_profile: str,
        profile: ProcessingProfile,
        hardware_acceleration: str = "auto",
        max_cpu_threads: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> NDArray[np.float32]:
        """Embed ephemeral augmented query images in-memory reusing the resident ONNX session."""
        if not images:
            return np.zeros((0, 0), dtype=np.float32)

        limits = RESOURCE_PROFILES[profile.value]
        batch_size = max(1, limits.batch_size)
        total = len(images)

        with self._lock:
            self._ensure_session(
                model_version_id=model_version_id,
                onnx_path=onnx_path,
                expected_sha256=expected_sha256,
                hardware_acceleration=hardware_acceleration,
                allow_hardware_acceleration=limits.allow_hardware_acceleration,
                max_cpu_threads=max_cpu_threads,
            )
            assert self._session is not None

            vectors_list: list[NDArray[np.float32]] = []
            for start in range(0, total, batch_size):
                if cancel_check is not None and cancel_check():
                    raise OperationCancelledError("Augmented visual query cancelled by user.")

                batch_slice = images[start : start + batch_size]
                tensors = [
                    preprocess_pil_image_for_vision(
                        im,
                        preprocess_profile=preprocess_profile,
                        target_size=self._input_size,
                        layout=self._input_layout,
                    )
                    for im in batch_slice
                ]
                batch_array = np.stack(tensors, axis=0)
                if self._input_dtype == np.dtype(np.float16):
                    batch_input: NDArray[Any] = batch_array.astype(np.float16)
                else:
                    batch_input = batch_array

                outputs = self._session.run(
                    [self._output_name],
                    {self._input_name: batch_input},
                )
                raw_out = np.asarray(outputs[0], dtype=np.float32)
                if raw_out.ndim == 3:
                    raw_out = raw_out.mean(axis=1)
                elif raw_out.ndim == 1:
                    raw_out = raw_out[None, :]
                elif raw_out.ndim != 2:
                    raise EmbeddingError(
                        "INVALID_ONNX_OUTPUT",
                        f"Unsupported visual embedding tensor rank: {raw_out.ndim}.",
                    )

                norms = np.linalg.norm(raw_out, axis=1)
                safe_norms = np.where(norms > 1e-12, norms, 1.0)
                normalized = raw_out / safe_norms[:, None]
                normalized = np.nan_to_num(normalized, nan=0.0, posinf=0.0, neginf=0.0)
                vectors_list.append(np.ascontiguousarray(normalized, dtype=np.float32))

            return np.concatenate(vectors_list, axis=0)


def load_video_embedding_matrix(
    *,
    artifacts_dir: Path,
    embedding_rows: list[tuple[str, int, int, str]],
) -> tuple[list[str], NDArray[np.float32]]:
    """Read unit-normalized float32 vectors from confined binary files in row order.

    Each tuple in embedding_rows is (frame_id, embedding_dim, storage_offset_bytes, rel_path).
    """
    if not embedding_rows:
        return [], np.zeros((0, 0), dtype=np.float32)

    dim = embedding_rows[0][1]
    row_bytes = dim * 4
    frame_ids: list[str] = []
    vectors: list[NDArray[np.float32]] = []
    file_cache: dict[str, bytes] = {}

    for frame_id, row_dim, offset, rel_path in embedding_rows:
        if row_dim != dim:
            continue
        blob = file_cache.get(rel_path)
        if blob is None:
            resolved = resolve_confined_artifact_path(artifacts_dir, rel_path, must_exist=True)
            blob = resolved.read_bytes()
            file_cache[rel_path] = blob
        end = offset + row_bytes
        if offset < 0 or end > len(blob):
            continue
        vec = np.frombuffer(blob[offset:end], dtype="<f4").astype(np.float32, copy=True)
        frame_ids.append(frame_id)
        vectors.append(vec)

    if not vectors:
        return [], np.zeros((0, dim), dtype=np.float32)
    return frame_ids, np.stack(vectors, axis=0)
