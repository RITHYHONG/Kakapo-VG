"""M7 offline transformation robustness, temporal sequence alignment & multimodal aggregation."""

from __future__ import annotations

from kakapo_vg_engine.matching.aggregator import (
    AggregatedEvidenceItem,
    AggregatedMatchResult,
    AggregatedSegmentItem,
    LibrarySegmentMatchOutcome,
    run_multimodal_library_matching,
)
from kakapo_vg_engine.matching.temporal import (
    TEMPORAL_ALGORITHM_VERSION,
    AlignedVisualSegment,
    FrameCorrespondence,
    TemporalAlignmentResult,
    align_video_pair_temporally,
)
from kakapo_vg_engine.matching.transforms import (
    AugmentationConfig,
    FrameSpatialData,
    SpatialPairMetrics,
    detect_and_trim_borders,
    extract_frame_spatial_features,
    verify_spatial_pair,
)

__all__ = [
    "TEMPORAL_ALGORITHM_VERSION",
    "AggregatedEvidenceItem",
    "AggregatedMatchResult",
    "AggregatedSegmentItem",
    "AlignedVisualSegment",
    "AugmentationConfig",
    "FrameCorrespondence",
    "FrameSpatialData",
    "LibrarySegmentMatchOutcome",
    "SpatialPairMetrics",
    "TemporalAlignmentResult",
    "align_video_pair_temporally",
    "detect_and_trim_borders",
    "extract_frame_spatial_features",
    "run_multimodal_library_matching",
    "verify_spatial_pair",
]
