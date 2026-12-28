"""Offline-first visual AI package: perceptual hashing, ONNX models, embeddings & similarity."""

from kakapo_vg_engine.vision.embedder import (
    ComputedFrameEmbedding,
    EmbeddingBatchResult,
    EmbeddingError,
    OnnxVisualEmbedder,
    load_video_embedding_matrix,
)
from kakapo_vg_engine.vision.model_manager import (
    MODEL_CATALOG,
    ModelCatalogEntry,
    ModelDownloadState,
    ModelManager,
    ModelManagerError,
    seed_model_catalog,
)
from kakapo_vg_engine.vision.perceptual import (
    PERCEPTUAL_ALGORITHM_VERSION,
    ComputedFrameFingerprint,
    batch_compute_fingerprints,
    compute_frame_fingerprint,
    dhash_similarity,
    hamming_distance_hex,
    histogram_cosine_similarity,
    phash_similarity,
)
from kakapo_vg_engine.vision.similarity import (
    ComparisonSummary,
    FrameMatchPair,
    FrameVisualInput,
    VideoComparisonResult,
    compare_video_frames,
)

__all__ = [
    "MODEL_CATALOG",
    "PERCEPTUAL_ALGORITHM_VERSION",
    "ComparisonSummary",
    "ComputedFrameEmbedding",
    "ComputedFrameFingerprint",
    "EmbeddingBatchResult",
    "EmbeddingError",
    "FrameMatchPair",
    "FrameVisualInput",
    "ModelCatalogEntry",
    "ModelDownloadState",
    "ModelManager",
    "ModelManagerError",
    "OnnxVisualEmbedder",
    "VideoComparisonResult",
    "batch_compute_fingerprints",
    "compare_video_frames",
    "compute_frame_fingerprint",
    "dhash_similarity",
    "hamming_distance_hex",
    "histogram_cosine_similarity",
    "load_video_embedding_matrix",
    "phash_similarity",
    "seed_model_catalog",
]
