"""Pinned ONNX vision model catalog, verified streaming download, and air-gapped local import."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from kakapo_vg_engine.contracts.schemas import utc_now_iso
from kakapo_vg_engine.db.models import ApplicationSetting, ModelRegistry, ModelVersion
from kakapo_vg_engine.security.paths import (
    PathSecurityError,
    resolve_confined_model_path,
    validate_import_model_path,
)

_CHUNK_SIZE = 64 * 1024  # 64 KiB streaming buffer
_ALLOWED_DOWNLOAD_HOST_SUFFIXES: tuple[str, ...] = ("huggingface.co", "hf.co")


class ModelManagerError(RuntimeError):
    """Sanitized operational error raised by local ONNX model management."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass(frozen=True)
class ModelCatalogEntry:
    model_key: str
    display_name: str
    modality: str
    license_spdx: str
    commercial_allowed: bool
    embedding_dim: int
    description: str
    version_tag: str
    format: str
    file_relative_path: str
    file_size_bytes: int
    expected_sha256: str
    download_url: str
    preprocess_profile: str  # "siglip" | "clip"
    recommended: bool = False


MODEL_CATALOG: tuple[ModelCatalogEntry, ...] = (
    ModelCatalogEntry(
        model_key="siglip-base-patch16-224",
        display_name="SigLIP Base (Patch16-224)",
        modality="visual",
        license_spdx="Apache-2.0",
        commercial_allowed=True,
        embedding_dim=768,
        description=(
            "Compact INT8 quantized Google SigLIP vision encoder (~90 MB). "
            "Recommended for 8 GB RAM laptops and fast local CPU/hardware inference."
        ),
        version_tag="v1",
        format="onnx_int8",
        file_relative_path="siglip-base-patch16-224/v1/vision_model_int8.onnx",
        file_size_bytes=94_098_316,
        expected_sha256="6d00762fcb4aef9bdee1b886fcccc7df466f9eae321e180f97d88e24fa13ac72",
        download_url=(
            "https://huggingface.co/Xenova/siglip-base-patch16-224/resolve/main/"
            "onnx/vision_model_int8.onnx"
        ),
        preprocess_profile="siglip",
        recommended=True,
    ),
    ModelCatalogEntry(
        model_key="siglip-base-patch16-224",
        display_name="SigLIP Base (Patch16-224)",
        modality="visual",
        license_spdx="Apache-2.0",
        commercial_allowed=True,
        embedding_dim=768,
        description=(
            "Half-precision FP16 Google SigLIP vision encoder (~178 MB) balancing "
            "high semantic recall with Apple Silicon CoreML compatibility."
        ),
        version_tag="v1",
        format="onnx_fp16",
        file_relative_path="siglip-base-patch16-224/v1/vision_model_fp16.onnx",
        file_size_bytes=186_142_673,
        expected_sha256="7287a8e9cbf4f2eedd66e8dc5cf584be03108f4e4a24331879ac6ef7ac7c878f",
        download_url=(
            "https://huggingface.co/Xenova/siglip-base-patch16-224/resolve/main/"
            "onnx/vision_model_fp16.onnx"
        ),
        preprocess_profile="siglip",
        recommended=False,
    ),
    ModelCatalogEntry(
        model_key="openclip-vit-b-32-laion2b",
        display_name="OpenCLIP ViT-B/32 (LAION-2B)",
        modality="visual",
        license_spdx="MIT",
        commercial_allowed=True,
        embedding_dim=512,
        description=(
            "Full-precision FP32 OpenCLIP ViT-B/32 vision encoder (~335 MB). "
            "Widely validated visual similarity baseline with MIT license."
        ),
        version_tag="laion2b_s34b_b79k",
        format="onnx_fp32",
        file_relative_path="openclip-vit-b-32-laion2b/laion2b_s34b_b79k/visual_model.onnx",
        file_size_bytes=351_613_724,
        expected_sha256="b9ce24b91a8c62ef8d40ea786051709c93140104cbf2b6b4a2cc270df3838f9c",
        download_url=(
            "https://huggingface.co/immich-app/ViT-B-32__laion2b-s34b-b79k/resolve/main/"
            "visual/model.onnx"
        ),
        preprocess_profile="clip",
        recommended=False,
    ),
)


@dataclass
class ModelDownloadState:
    model_version_id: str
    status: str  # "downloading" | "verifying" | "completed" | "failed" | "cancelled"
    bytes_downloaded: int = 0
    total_bytes: int = 0
    progress_percent: float = 0.0
    error_message: str | None = None


def _is_allowed_download_host(host: str | None) -> bool:
    if not host:
        return False
    lowered = host.lower().rstrip(".")
    return any(
        lowered == suffix or lowered.endswith(f".{suffix}")
        for suffix in _ALLOWED_DOWNLOAD_HOST_SUFFIXES
    )


def _enforce_https_allowlist(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise ModelManagerError(
            "INSECURE_DOWNLOAD_URL",
            "Refused non-HTTPS redirect while downloading model weights.",
            retryable=False,
        )
    if not _is_allowed_download_host(request.url.host):
        raise ModelManagerError(
            "DISALLOWED_DOWNLOAD_HOST",
            "Refused redirect to an untrusted model download host.",
            retryable=False,
        )


def compute_sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def seed_model_catalog(
    session: Session,
    models_dir: Path,
    catalog: tuple[ModelCatalogEntry, ...] = MODEL_CATALOG,
) -> dict[tuple[str, str, str], str]:
    """Idempotently seed model_registry & model_versions and reconcile disk state on startup."""
    now = utc_now_iso()
    providers_json = json.dumps(
        ["CoreMLExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider"]
    )
    version_id_map: dict[tuple[str, str, str], str] = {}

    for entry in catalog:
        reg = session.scalar(
            select(ModelRegistry).where(ModelRegistry.model_key == entry.model_key)
        )
        if reg is None:
            reg = ModelRegistry(
                id=str(uuid.uuid4()),
                model_key=entry.model_key,
                display_name=entry.display_name,
                modality=entry.modality,
                license_spdx=entry.license_spdx,
                commercial_allowed=1 if entry.commercial_allowed else 0,
                embedding_dim=entry.embedding_dim,
                description=entry.description,
                created_at=now,
            )
            session.add(reg)
            session.flush()

        ver = session.scalar(
            select(ModelVersion).where(
                ModelVersion.model_id == reg.id,
                ModelVersion.version_tag == entry.version_tag,
                ModelVersion.format == entry.format,
            )
        )
        if ver is None:
            ver = ModelVersion(
                id=str(uuid.uuid4()),
                model_id=reg.id,
                version_tag=entry.version_tag,
                format=entry.format,
                file_relative_path=entry.file_relative_path,
                file_size_bytes=entry.file_size_bytes,
                expected_sha256=entry.expected_sha256,
                verified_sha256=None,
                install_status="not_installed",
                supported_providers_json=providers_json,
                created_at=now,
            )
            session.add(ver)
            session.flush()
        else:
            # Keep pinned catalog expectations authoritative if unset
            if not ver.file_relative_path:
                ver.file_relative_path = entry.file_relative_path
            if ver.file_size_bytes is None:
                ver.file_size_bytes = entry.file_size_bytes

        version_id_map[(entry.model_key, entry.version_tag, entry.format)] = ver.id

    # Recover any orphaned 'downloading' rows and verify installed weights still exist on disk
    all_versions = list(session.scalars(select(ModelVersion)).all())
    for ver in all_versions:
        if ver.install_status == "downloading":
            ver.install_status = "not_installed"
            ver.verified_sha256 = None
        elif ver.install_status == "installed":
            if not ver.file_relative_path:
                ver.install_status = "not_installed"
                ver.verified_sha256 = None
            else:
                try:
                    resolve_confined_model_path(models_dir, ver.file_relative_path, must_exist=True)
                except PathSecurityError:
                    ver.install_status = "not_installed"
                    ver.verified_sha256 = None

    # Clean stray partial downloads left behind by an unclean shutdown
    if models_dir.is_dir():
        for part_file in models_dir.rglob("*.part"):
            if part_file.is_file() and not part_file.is_symlink():
                with contextlib.suppress(OSError):
                    part_file.unlink()

    session.commit()
    return version_id_map


class ModelManager:
    """Coordinates pinned ONNX model catalog lookups, verified downloads, and air-gapped imports."""

    def __init__(
        self,
        *,
        models_dir: Path,
        session_factory: sessionmaker[Session],
        catalog: tuple[ModelCatalogEntry, ...] = MODEL_CATALOG,
        on_model_unloaded: Callable[[str], None] | None = None,
    ) -> None:
        self._models_dir = models_dir
        self._session_factory = session_factory
        self._catalog = catalog
        self._catalog_by_triplet: dict[tuple[str, str, str], ModelCatalogEntry] = {
            (e.model_key, e.version_tag, e.format): e for e in catalog
        }
        self._on_model_unloaded = on_model_unloaded
        self._lock = threading.Lock()
        self._download_states: dict[str, ModelDownloadState] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
        self._threads: dict[str, threading.Thread] = {}

    def lookup_catalog_entry(
        self, model_key: str, version_tag: str, fmt: str
    ) -> ModelCatalogEntry | None:
        return self._catalog_by_triplet.get((model_key, version_tag, fmt))

    def get_download_state(self, model_version_id: str) -> ModelDownloadState | None:
        with self._lock:
            state = self._download_states.get(model_version_id)
            if state is None:
                return None
            return ModelDownloadState(
                model_version_id=state.model_version_id,
                status=state.status,
                bytes_downloaded=state.bytes_downloaded,
                total_bytes=state.total_bytes,
                progress_percent=state.progress_percent,
                error_message=state.error_message,
            )

    def _get_active_model_setting(self, session: Session) -> str | None:
        row = session.get(ApplicationSetting, "processing.active_visual_model")
        if row is None:
            return None
        val = json.loads(row.value_json)
        return str(val) if isinstance(val, str) and val.strip() else None

    def _set_active_model_setting(self, session: Session, model_version_id: str | None) -> None:
        now = utc_now_iso()
        row = session.get(ApplicationSetting, "processing.active_visual_model")
        if row is None:
            session.add(
                ApplicationSetting(
                    key="processing.active_visual_model",
                    value_json=json.dumps(model_version_id),
                    category="processing",
                    updated_at=now,
                )
            )
        else:
            row.value_json = json.dumps(model_version_id)
            row.updated_at = now

    def resolve_active_installed_model(
        self, session: Session, preferred_version_id: str | None = None
    ) -> tuple[ModelVersion, ModelRegistry, Path, str] | None:
        """Return (ModelVersion, ModelRegistry, resolved_onnx_path, preprocess_profile) or None."""
        candidate_id = preferred_version_id or self._get_active_model_setting(session)
        ver: ModelVersion | None = None
        if candidate_id:
            found = session.get(ModelVersion, candidate_id)
            if found is not None and found.install_status == "installed":
                ver = found

        if ver is None and preferred_version_id is None:
            ver = session.scalar(
                select(ModelVersion)
                .where(ModelVersion.install_status == "installed")
                .order_by(ModelVersion.file_size_bytes.asc())
                .limit(1)
            )

        if ver is None or not ver.file_relative_path:
            return None

        reg = session.get(ModelRegistry, ver.model_id)
        if reg is None:
            return None

        try:
            onnx_path = resolve_confined_model_path(
                self._models_dir, ver.file_relative_path, must_exist=True
            )
        except PathSecurityError:
            ver.install_status = "not_installed"
            ver.verified_sha256 = None
            session.commit()
            return None

        entry = self.lookup_catalog_entry(reg.model_key, ver.version_tag, ver.format)
        preprocess_profile = entry.preprocess_profile if entry is not None else "siglip"
        return ver, reg, onnx_path, preprocess_profile

    def start_download(self, model_version_id: str) -> ModelDownloadState:
        """Start an explicit user-requested streaming HTTPS download with SHA-256 verification."""
        with self._session_factory() as session:
            ver = session.get(ModelVersion, model_version_id)
            if ver is None:
                raise ModelManagerError(
                    "MODEL_NOT_FOUND", "Requested model version does not exist."
                )
            reg = session.get(ModelRegistry, ver.model_id)
            if reg is None:
                raise ModelManagerError("MODEL_NOT_FOUND", "Parent model registry row is missing.")
            entry = self.lookup_catalog_entry(reg.model_key, ver.version_tag, ver.format)
            if entry is None:
                raise ModelManagerError(
                    "MODEL_NOT_DOWNLOADABLE",
                    "This model version is not in the pinned HTTPS download catalog.",
                )
            if ver.install_status == "installed":
                return ModelDownloadState(
                    model_version_id=model_version_id,
                    status="completed",
                    bytes_downloaded=ver.file_size_bytes or entry.file_size_bytes,
                    total_bytes=ver.file_size_bytes or entry.file_size_bytes,
                    progress_percent=100.0,
                )

        with self._lock:
            existing = self._download_states.get(model_version_id)
            if existing is not None and existing.status in {"downloading", "verifying"}:
                return ModelDownloadState(
                    model_version_id=existing.model_version_id,
                    status=existing.status,
                    bytes_downloaded=existing.bytes_downloaded,
                    total_bytes=existing.total_bytes,
                    progress_percent=existing.progress_percent,
                    error_message=existing.error_message,
                )

            cancel_flag = threading.Event()
            state = ModelDownloadState(
                model_version_id=model_version_id,
                status="downloading",
                bytes_downloaded=0,
                total_bytes=entry.file_size_bytes,
                progress_percent=0.0,
                error_message=None,
            )
            self._cancel_flags[model_version_id] = cancel_flag
            self._download_states[model_version_id] = state

            with self._session_factory() as session:
                db_ver = session.get(ModelVersion, model_version_id)
                if db_ver is not None:
                    db_ver.install_status = "downloading"
                    session.commit()

            thread = threading.Thread(
                target=self._run_download_worker,
                args=(model_version_id, entry, cancel_flag),
                name=f"kakapo-model-dl-{model_version_id[:8]}",
                daemon=True,
            )
            self._threads[model_version_id] = thread
            thread.start()

            return ModelDownloadState(
                model_version_id=state.model_version_id,
                status=state.status,
                bytes_downloaded=state.bytes_downloaded,
                total_bytes=state.total_bytes,
                progress_percent=state.progress_percent,
                error_message=state.error_message,
            )

    def _run_download_worker(
        self,
        model_version_id: str,
        entry: ModelCatalogEntry,
        cancel_flag: threading.Event,
    ) -> None:
        target_path = resolve_confined_model_path(
            self._models_dir, entry.file_relative_path, must_exist=False
        )
        target_path.parent.mkdir(parents=True, exist_ok=True)
        part_path = target_path.with_suffix(".onnx.part")

        try:
            timeout = httpx.Timeout(connect=20.0, read=60.0, write=20.0, pool=10.0)
            with (
                httpx.Client(
                    verify=True,
                    follow_redirects=True,
                    max_redirects=5,
                    timeout=timeout,
                    event_hooks={"request": [_enforce_https_allowlist]},
                ) as client,
                client.stream("GET", entry.download_url) as response,
            ):
                response.raise_for_status()
                content_length = int(response.headers.get("content-length") or 0)
                total_bytes = content_length or entry.file_size_bytes
                hasher = hashlib.sha256()
                downloaded = 0

                with part_path.open("wb") as out_fh:
                    for chunk in response.iter_bytes(chunk_size=_CHUNK_SIZE):
                        if cancel_flag.is_set():
                            raise _DownloadCancelledError("Model download cancelled by user.")
                        if not chunk:
                            continue
                        out_fh.write(chunk)
                        hasher.update(chunk)
                        downloaded += len(chunk)
                        pct = (
                            min(99.0, round((downloaded / total_bytes) * 100.0, 1))
                            if total_bytes > 0
                            else 0.0
                        )
                        with self._lock:
                            st = self._download_states.get(model_version_id)
                            if st is not None:
                                st.bytes_downloaded = downloaded
                                st.total_bytes = total_bytes
                                st.progress_percent = pct

            with self._lock:
                st = self._download_states.get(model_version_id)
                if st is not None:
                    st.status = "verifying"
                    st.progress_percent = 99.5

            actual_sha256 = hasher.hexdigest()
            if actual_sha256.lower() != entry.expected_sha256.lower():
                raise ModelManagerError(
                    "MODEL_CHECKSUM_MISMATCH",
                    "Downloaded model file failed SHA-256 verification and was discarded.",
                    retryable=True,
                )

            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(part_path, 0o600)
            os.replace(part_path, target_path)
            final_size = target_path.stat().st_size

            with self._session_factory() as session:
                ver = session.get(ModelVersion, model_version_id)
                if ver is not None:
                    ver.install_status = "installed"
                    ver.verified_sha256 = actual_sha256
                    ver.file_size_bytes = final_size
                    ver.file_relative_path = entry.file_relative_path
                    if self._get_active_model_setting(session) is None:
                        self._set_active_model_setting(session, model_version_id)
                    session.commit()

            with self._lock:
                self._download_states[model_version_id] = ModelDownloadState(
                    model_version_id=model_version_id,
                    status="completed",
                    bytes_downloaded=final_size,
                    total_bytes=final_size,
                    progress_percent=100.0,
                    error_message=None,
                )

        except _DownloadCancelledError as exc:
            with contextlib.suppress(OSError):
                part_path.unlink(missing_ok=True)
            with self._session_factory() as session:
                ver = session.get(ModelVersion, model_version_id)
                if ver is not None and ver.install_status == "downloading":
                    ver.install_status = "not_installed"
                    session.commit()
            with self._lock:
                self._download_states[model_version_id] = ModelDownloadState(
                    model_version_id=model_version_id,
                    status="cancelled",
                    bytes_downloaded=0,
                    total_bytes=entry.file_size_bytes,
                    progress_percent=0.0,
                    error_message=str(exc),
                )
        except ModelManagerError as exc:
            with contextlib.suppress(OSError):
                part_path.unlink(missing_ok=True)
            with self._session_factory() as session:
                ver = session.get(ModelVersion, model_version_id)
                if ver is not None:
                    ver.install_status = (
                        "corrupted" if exc.code == "MODEL_CHECKSUM_MISMATCH" else "not_installed"
                    )
                    ver.verified_sha256 = None
                    session.commit()
            with self._lock:
                self._download_states[model_version_id] = ModelDownloadState(
                    model_version_id=model_version_id,
                    status="failed",
                    bytes_downloaded=0,
                    total_bytes=entry.file_size_bytes,
                    progress_percent=0.0,
                    error_message=exc.message,
                )
        except Exception:  # noqa: BLE001
            with contextlib.suppress(OSError):
                part_path.unlink(missing_ok=True)
            with self._session_factory() as session:
                ver = session.get(ModelVersion, model_version_id)
                if ver is not None and ver.install_status == "downloading":
                    ver.install_status = "not_installed"
                    session.commit()
            with self._lock:
                self._download_states[model_version_id] = ModelDownloadState(
                    model_version_id=model_version_id,
                    status="failed",
                    bytes_downloaded=0,
                    total_bytes=entry.file_size_bytes,
                    progress_percent=0.0,
                    error_message=(
                        "Unable to download model weights over HTTPS. Verify your network "
                        "connection or import a local .onnx file offline."
                    ),
                )
        finally:
            with self._lock:
                self._cancel_flags.pop(model_version_id, None)
                self._threads.pop(model_version_id, None)

    def cancel_download(self, model_version_id: str) -> bool:
        with self._lock:
            flag = self._cancel_flags.get(model_version_id)
            if flag is None:
                return False
            flag.set()
            return True

    def import_local_model(self, model_version_id: str, source_path: str) -> tuple[str, int]:
        """Import and strictly SHA-256 verify a local .onnx model file for air-gapped use."""
        canonical = validate_import_model_path(source_path)

        with self._session_factory() as session:
            ver = session.get(ModelVersion, model_version_id)
            if ver is None:
                raise ModelManagerError(
                    "MODEL_NOT_FOUND", "Requested model version does not exist."
                )
            if not ver.file_relative_path:
                raise ModelManagerError(
                    "INVALID_MODEL_CONFIG", "Model version has no target storage path."
                )
            expected_sha256 = ver.expected_sha256
            rel_path = ver.file_relative_path

        actual_sha256 = compute_sha256_file(canonical)
        if actual_sha256.lower() != expected_sha256.lower():
            raise ModelManagerError(
                "MODEL_CHECKSUM_MISMATCH",
                (
                    "Selected .onnx file failed SHA-256 checksum verification for this model "
                    "version and was rejected."
                ),
                retryable=False,
            )

        target_path = resolve_confined_model_path(self._models_dir, rel_path, must_exist=False)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        temp_copy = target_path.with_suffix(".onnx.part")

        try:
            shutil.copyfile(canonical, temp_copy)
            if os.name == "posix":
                with contextlib.suppress(OSError):
                    os.chmod(temp_copy, 0o600)
            os.replace(temp_copy, target_path)
            final_size = target_path.stat().st_size
        except OSError as exc:
            with contextlib.suppress(OSError):
                temp_copy.unlink(missing_ok=True)
            raise ModelManagerError(
                "MODEL_IMPORT_IO_ERROR",
                "Failed to copy verified model weights into local application storage.",
                retryable=True,
            ) from exc

        with self._session_factory() as session:
            ver = session.get(ModelVersion, model_version_id)
            if ver is None:
                raise ModelManagerError(
                    "MODEL_NOT_FOUND", "Requested model version no longer exists."
                )
            ver.install_status = "installed"
            ver.verified_sha256 = actual_sha256
            ver.file_size_bytes = final_size
            if self._get_active_model_setting(session) is None:
                self._set_active_model_setting(session, model_version_id)
            session.commit()

        with self._lock:
            self._download_states.pop(model_version_id, None)

        return actual_sha256, final_size

    def activate_model(self, model_version_id: str) -> None:
        with self._session_factory() as session:
            ver = session.get(ModelVersion, model_version_id)
            if ver is None:
                raise ModelManagerError(
                    "MODEL_NOT_FOUND", "Requested model version does not exist."
                )
            if ver.install_status != "installed" or not ver.file_relative_path:
                raise ModelManagerError(
                    "MODEL_NOT_INSTALLED",
                    "Download or import this model before setting it as active.",
                )
            try:
                resolve_confined_model_path(
                    self._models_dir, ver.file_relative_path, must_exist=True
                )
            except PathSecurityError as exc:
                ver.install_status = "not_installed"
                ver.verified_sha256 = None
                session.commit()
                raise ModelManagerError(
                    "MODEL_NOT_INSTALLED",
                    "Model file is missing from local storage. Re-download or import it.",
                ) from exc

            self._set_active_model_setting(session, model_version_id)
            session.commit()

    def delete_model_weights(self, model_version_id: str) -> int:
        """Remove local model weights and compiled CoreML cache while keeping DB catalog row."""
        self.cancel_download(model_version_id)
        if self._on_model_unloaded is not None:
            self._on_model_unloaded(model_version_id)

        freed_bytes = 0
        with self._session_factory() as session:
            ver = session.get(ModelVersion, model_version_id)
            if ver is None:
                raise ModelManagerError(
                    "MODEL_NOT_FOUND", "Requested model version does not exist."
                )

            if ver.file_relative_path:
                try:
                    target = resolve_confined_model_path(
                        self._models_dir, ver.file_relative_path, must_exist=False
                    )
                    if target.is_file():
                        freed_bytes += target.stat().st_size
                        target.unlink(missing_ok=True)
                    part = target.with_suffix(".onnx.part")
                    if part.is_file():
                        freed_bytes += part.stat().st_size
                        part.unlink(missing_ok=True)
                except (PathSecurityError, OSError):
                    pass

            # Remove compiled CoreML cache directory for this version if present
            cache_dir = (self._models_dir / "cache" / model_version_id).resolve()
            resolved_root = self._models_dir.resolve()
            with contextlib.suppress(ValueError, OSError):
                cache_dir.relative_to(resolved_root)
                if cache_dir.is_dir():
                    shutil.rmtree(cache_dir, ignore_errors=True)

            ver.install_status = "not_installed"
            ver.verified_sha256 = None

            if self._get_active_model_setting(session) == model_version_id:
                fallback = session.scalar(
                    select(ModelVersion.id)
                    .where(
                        ModelVersion.install_status == "installed",
                        ModelVersion.id != model_version_id,
                    )
                    .limit(1)
                )
                self._set_active_model_setting(session, fallback)

            session.commit()

        with self._lock:
            self._download_states.pop(model_version_id, None)

        return freed_bytes

    def shutdown(self) -> None:
        with self._lock:
            flags = list(self._cancel_flags.values())
            threads = list(self._threads.values())
        for flag in flags:
            flag.set()
        for thread in threads:
            thread.join(timeout=3.0)


class _DownloadCancelledError(Exception):
    """Internal sentinel raised when a user cancels an active model download."""
