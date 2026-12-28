"""Offline PySceneDetect shot boundary detection and representative keyframe planning."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from scenedetect import AdaptiveDetector, ContentDetector, SceneManager, open_video
from scenedetect.video_stream import VideoStream

from kakapo_vg_engine.config import RESOURCE_PROFILES
from kakapo_vg_engine.contracts.schemas import (
    ProcessingProfile,
    SceneDetectorType,
    SceneSensitivity,
)
from kakapo_vg_engine.media.ffmpeg import MediaProcessingError
from kakapo_vg_engine.media.hashing import OperationCancelledError

# Tuned PySceneDetect parameter presets for creator edits across sensitivity tiers.
ADAPTIVE_PRESETS: dict[SceneSensitivity, dict[str, float]] = {
    SceneSensitivity.LOW: {"adaptive_threshold": 4.0, "min_content_val": 20.0},
    SceneSensitivity.DEFAULT: {"adaptive_threshold": 3.0, "min_content_val": 15.0},
    SceneSensitivity.HIGH: {"adaptive_threshold": 2.2, "min_content_val": 10.0},
}

CONTENT_PRESETS: dict[SceneSensitivity, dict[str, float]] = {
    SceneSensitivity.LOW: {"threshold": 34.0},
    SceneSensitivity.DEFAULT: {"threshold": 27.0},
    SceneSensitivity.HIGH: {"threshold": 20.0},
}


@dataclass(frozen=True)
class DetectedSceneInfo:
    scene_index: int
    start_time_sec: float
    end_time_sec: float
    start_frame: int
    end_frame: int
    detector_name: str
    detector_params: dict[str, Any]


@dataclass(frozen=True)
class SceneDetectionResult:
    scenes: list[DetectedSceneInfo]
    detector_name: str
    detector_params: dict[str, Any]
    total_frames_analyzed: int
    fps: float
    duration_seconds: float
    frame_skip: int


@dataclass(frozen=True)
class PlannedSceneFrame:
    scene_id: str
    scene_index: int
    timestamp_sec: float


class _CancellableVideoStream:
    """Thin proxy around PySceneDetect VideoStream enabling live progress and cancellation."""

    def __init__(
        self,
        inner: Any,
        *,
        scene_manager: SceneManager,
        total_frames: int,
        cancel_check: Callable[[], bool] | None,
        progress_callback: Callable[[float], None] | None,
    ) -> None:
        self._inner = inner
        self._scene_manager = scene_manager
        self._total_frames = max(0, total_frames)
        self._cancel_check = cancel_check
        self._progress_callback = progress_callback
        self._reads = 0
        self._last_pct = -1.0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def read(self, decode: bool = True) -> Any:
        self._reads += 1
        if self._reads % 15 == 0:
            if self._cancel_check is not None and self._cancel_check():
                self._scene_manager.stop()
                return False
            if self._progress_callback is not None and self._total_frames > 0:
                current = int(self._inner.position.frame_num)
                pct = max(0.0, min(99.0, (current / self._total_frames) * 100.0))
                if pct - self._last_pct >= 2.0:
                    self._last_pct = pct
                    self._progress_callback(pct)
        return self._inner.read(decode=decode)


def detect_video_scenes(
    *,
    source_path: Path,
    detector: SceneDetectorType = SceneDetectorType.ADAPTIVE,
    sensitivity: SceneSensitivity = SceneSensitivity.DEFAULT,
    min_scene_len_seconds: float = 0.6,
    profile: ProcessingProfile = ProcessingProfile.BALANCED,
    duration_seconds: float | None = None,
    fps_hint: float | None = None,
    cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> SceneDetectionResult:
    """Detect shot boundaries offline via PySceneDetect with bounded RAM and cancellation."""
    if cancel_check is not None and cancel_check():
        raise OperationCancelledError("Scene detection cancelled before start.")

    try:
        video = open_video(str(source_path), backend="opencv")
    except Exception as exc:  # noqa: BLE001
        raise MediaProcessingError(
            "SCENE_VIDEO_OPEN_FAILED",
            "Unable to open local video stream for scene detection.",
            retryable=False,
        ) from exc

    try:
        stream_fps = float(video.frame_rate or 0.0)
        fps = stream_fps if stream_fps > 0.0 else float(fps_hint or 24.0)
        stream_duration_tc = video.duration
        total_frames = int(stream_duration_tc.frame_num) if stream_duration_tc else 0
        stream_duration_sec = (
            float(stream_duration_tc.seconds) if stream_duration_tc else 0.0
        )
        effective_duration = (
            stream_duration_sec if stream_duration_sec > 0.0 else float(duration_seconds or 0.0)
        )

        clamped_min_sec = max(0.2, min(10.0, float(min_scene_len_seconds)))
        min_scene_frames = max(1, int(round(clamped_min_sec * fps)))

        scene_manager = SceneManager()
        # Automatically downscale HD/4K frames in memory for 8 GB RAM safety and speed.
        scene_manager.auto_downscale = True

        detector_name: str
        detector_params: dict[str, Any]
        if detector == SceneDetectorType.CONTENT:
            preset = CONTENT_PRESETS[sensitivity]
            detector_name = "ContentDetector"
            detector_params = {
                "detector": detector.value,
                "sensitivity": sensitivity.value,
                "threshold": preset["threshold"],
                "min_scene_len_seconds": clamped_min_sec,
                "min_scene_len_frames": min_scene_frames,
            }
            scene_manager.add_detector(
                ContentDetector(
                    threshold=preset["threshold"],
                    min_scene_len=min_scene_frames,
                )
            )
        else:
            preset = ADAPTIVE_PRESETS[sensitivity]
            detector_name = "AdaptiveDetector"
            detector_params = {
                "detector": detector.value,
                "sensitivity": sensitivity.value,
                "adaptive_threshold": preset["adaptive_threshold"],
                "min_content_val": preset["min_content_val"],
                "min_scene_len_seconds": clamped_min_sec,
                "min_scene_len_frames": min_scene_frames,
            }
            scene_manager.add_detector(
                AdaptiveDetector(
                    adaptive_threshold=preset["adaptive_threshold"],
                    min_content_val=preset["min_content_val"],
                    min_scene_len=min_scene_frames,
                )
            )

        frame_skip = 1 if profile == ProcessingProfile.ECO else 0
        proxy = _CancellableVideoStream(
            video,
            scene_manager=scene_manager,
            total_frames=total_frames,
            cancel_check=cancel_check,
            progress_callback=progress_callback,
        )

        try:
            frames_analyzed = int(
                scene_manager.detect_scenes(
                    video=cast(VideoStream, proxy),
                    frame_skip=frame_skip,
                    show_progress=False,
                )
            )
        except OperationCancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise MediaProcessingError(
                "SCENE_DETECTION_FAILED",
                "PySceneDetect encountered an error while analyzing video scenes.",
                retryable=False,
            ) from exc

        if cancel_check is not None and cancel_check():
            raise OperationCancelledError("Scene detection cancelled by user.")

        raw_scenes = scene_manager.get_scene_list(start_in_scene=True)
        detected: list[DetectedSceneInfo] = []
        for idx, (start_tc, end_tc) in enumerate(raw_scenes):
            start_sec = round(max(0.0, float(start_tc.seconds)), 3)
            end_sec = round(max(start_sec, float(end_tc.seconds)), 3)
            start_frame = max(0, int(start_tc.frame_num))
            end_frame = max(start_frame, int(end_tc.frame_num))
            detected.append(
                DetectedSceneInfo(
                    scene_index=idx,
                    start_time_sec=start_sec,
                    end_time_sec=end_sec,
                    start_frame=start_frame,
                    end_frame=end_frame,
                    detector_name=detector_name,
                    detector_params=detector_params,
                )
            )

        # Guarantee at least 1 continuous scene covering the clip for very short/single-shot videos.
        if not detected:
            fallback_end = round(max(0.0, effective_duration), 3)
            fallback_frames = max(1, frames_analyzed or total_frames)
            detected.append(
                DetectedSceneInfo(
                    scene_index=0,
                    start_time_sec=0.0,
                    end_time_sec=fallback_end,
                    start_frame=0,
                    end_frame=fallback_frames,
                    detector_name=detector_name,
                    detector_params=detector_params,
                )
            )

        final_duration = (
            detected[-1].end_time_sec if detected[-1].end_time_sec > 0.0 else effective_duration
        )

        return SceneDetectionResult(
            scenes=detected,
            detector_name=detector_name,
            detector_params=detector_params,
            total_frames_analyzed=frames_analyzed,
            fps=round(fps, 4),
            duration_seconds=round(final_duration, 3),
            frame_skip=frame_skip,
        )
    finally:
        with contextlib.suppress(Exception):
            video.close()
        cap = getattr(video, "capture", None)
        if cap is not None:
            with contextlib.suppress(Exception):
                cap.release()


def plan_scene_keyframe_timestamps(
    *,
    persisted_scenes: list[tuple[str, int, float, float]],
    profile: ProcessingProfile,
    duration_seconds: float | None = None,
) -> list[PlannedSceneFrame]:
    """Plan inset representative keyframe timestamps across detected scenes.

    persisted_scenes items are (scene_id, scene_index, start_time_sec, end_time_sec).
    """
    limits = RESOURCE_PROFILES[profile.value]

    if profile == ProcessingProfile.ECO:
        long_threshold = 15.0
        long_step = 7.5
    elif profile == ProcessingProfile.PERFORMANCE:
        long_threshold = 6.0
        long_step = 2.0
    else:
        long_threshold = 10.0
        long_step = 4.0

    planned_per_scene: list[list[PlannedSceneFrame]] = []
    for scene_id, scene_index, start_sec, end_sec in persisted_scenes:
        span = max(0.0, end_sec - start_sec)
        max_ts = (
            max(0.0, duration_seconds - 0.05)
            if duration_seconds is not None and duration_seconds > 0.1
            else end_sec
        )

        def _clamp(t: float, s: float = start_sec, e: float = end_sec, m: float = max_ts) -> float:
            upper = min(e, m) if e > 0.0 else m
            return round(max(s, min(upper, t)), 3)

        timestamps: list[float]
        if span <= 3.0:
            timestamps = [_clamp(start_sec + span * 0.5)]
        elif span <= long_threshold:
            timestamps = [
                _clamp(start_sec + span * 0.15),
                _clamp(start_sec + span * 0.50),
                _clamp(start_sec + span * 0.85),
            ]
        else:
            inset = min(0.5, span * 0.05)
            t = start_sec + inset
            end_anchor = end_sec - inset
            timestamps = []
            while t < end_anchor - (long_step * 0.35):
                timestamps.append(_clamp(t))
                t += long_step
            timestamps.append(_clamp(end_anchor))

        # Deduplicate close timestamps within the same scene while preserving order
        deduped: list[PlannedSceneFrame] = []
        for ts in timestamps:
            if not deduped or abs(ts - deduped[-1].timestamp_sec) >= 0.08:
                deduped.append(
                    PlannedSceneFrame(
                        scene_id=scene_id,
                        scene_index=scene_index,
                        timestamp_sec=ts,
                    )
                )
        if not deduped:
            deduped.append(
                PlannedSceneFrame(
                    scene_id=scene_id,
                    scene_index=scene_index,
                    timestamp_sec=_clamp(start_sec),
                )
            )
        planned_per_scene.append(deduped)

    flat = [item for group in planned_per_scene for item in group]
    if len(flat) <= limits.max_frames_per_video:
        return flat

    # If a very long video exceeds max_frames_per_video, keep midpoints first then thin evenly.
    midpoints = [group[len(group) // 2] for group in planned_per_scene]
    if len(midpoints) <= limits.max_frames_per_video:
        return midpoints

    stride = len(midpoints) / limits.max_frames_per_video
    return [midpoints[int(i * stride)] for i in range(limits.max_frames_per_video)]
