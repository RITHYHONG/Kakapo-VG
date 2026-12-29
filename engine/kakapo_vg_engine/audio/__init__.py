"""Offline audio extraction, dual-engine fingerprinting, and timestamp-aligned matching."""

from __future__ import annotations

from kakapo_vg_engine.audio.extractor import (
    AudioProcessingError,
    ProbedAudioInfo,
    extract_normalized_mono_wav,
    probe_audio_file,
)
from kakapo_vg_engine.audio.fingerprint import (
    ALGO_CHROMA_SUBFP_V1,
    ALGO_CHROMAPRINT_FPCALC,
    AUDIO_CHANNELS,
    AUDIO_SAMPLE_RATE,
    PATCH_SPAN_SECONDS,
    SUBFP_STEP_SECONDS,
    ComputedAudioFingerprint,
    active_audio_algorithm,
    decode_raw_fingerprint_blob,
    fingerprint_normalized_wav,
    resolve_fpcalc_binary,
)
from kakapo_vg_engine.audio.matcher import (
    AlignedAudioSegment,
    AudioReferenceMatch,
    AudioSearchOutcome,
    IndexedAudioCandidate,
    match_audio_against_candidates,
)

__all__ = [
    "ALGO_CHROMAPRINT_FPCALC",
    "ALGO_CHROMA_SUBFP_V1",
    "AUDIO_CHANNELS",
    "AUDIO_SAMPLE_RATE",
    "PATCH_SPAN_SECONDS",
    "SUBFP_STEP_SECONDS",
    "AlignedAudioSegment",
    "AudioProcessingError",
    "AudioReferenceMatch",
    "AudioSearchOutcome",
    "ComputedAudioFingerprint",
    "IndexedAudioCandidate",
    "ProbedAudioInfo",
    "active_audio_algorithm",
    "decode_raw_fingerprint_blob",
    "extract_normalized_mono_wav",
    "fingerprint_normalized_wav",
    "match_audio_against_candidates",
    "probe_audio_file",
    "resolve_fpcalc_binary",
]
