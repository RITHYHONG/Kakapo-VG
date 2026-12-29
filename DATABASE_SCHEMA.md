# Kakapo VG — Local Database Schema

**Engine:** SQLite 3 (`WAL` journal mode, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`)  
**ORM / Migrations:** SQLAlchemy 2.0 + Alembic (`engine/alembic/versions/0001_initial_schema.py` → `0002_collection_audio_assets.py`)  
**Storage Principle:** Structured metadata, audit logs, relationships, and evidence pointers live in SQLite. Large binary payloads (extracted frames, thumbnails, float16/float32 embedding tensors, USearch vector indexes, PDF binaries) live on disk under `<data_dir>/artifacts/` and are referenced by relative path + SHA-256 checksum.

---

## 1. Entity Relationship Overview

```
reference_collections ──< collection_videos >── videos
                                                  │
          ┌───────────────┬───────────────────────┼───────────────────────┐
          ▼               ▼                       ▼                       ▼
    video_assets    video_metadata            scan_jobs               audio_assets
                          │                       │                       │
                          │         ┌─────────────┼────────────┐          ▼
                          │         ▼             ▼            ▼   audio_fingerprints
                          │  scan_job_events   matches      reports
                          │                       │
                          │            ┌──────────┴──────────┐
                          │            ▼                     ▼
                          │     match_segments      source_candidates
                          │            │
                          │            ▼
                          │     match_evidence
                          │
                    ┌─────┴──────┐
                    ▼            ▼
                 scenes   extracted_frames ──┬── frame_fingerprints
                                             └── frame_embeddings ──▶ model_versions ──▶ model_registry
                                                                             │
                                                                      index_versions
```

---

## 2. Complete Table Reference (All 22 Required Tables)

### 1. `videos`
Primary catalog of all imported videos (both `query` videos under investigation and `reference` library videos).
- `id` (`TEXT PRIMARY KEY`, UUIDv4)
- `role` (`TEXT NOT NULL`, `CHECK (role IN ('query', 'reference'))`)
- `display_name` (`TEXT NOT NULL`)
- `original_filename` (`TEXT NOT NULL`)
- `source_path` (`TEXT NOT NULL`) — canonical path on user's filesystem (never modified in-place)
- `managed_copy_path` (`TEXT NULL`) — populated only if user opts into managed storage
- `file_size_bytes` (`INTEGER NOT NULL`)
- `sha256_checksum` (`TEXT NOT NULL`) — indexed for instant exact duplicate detection
- `mime_type` (`TEXT NULL`)
- `container_format` (`TEXT NULL`)
- `import_status` (`TEXT NOT NULL`, `CHECK (import_status IN ('imported', 'missing_source', 'corrupted', 'archived'))`)
- `indexing_status` (`TEXT NOT NULL`, `CHECK (indexing_status IN ('not_indexed', 'indexing', 'indexed', 'stale', 'failed'))`)
- `notes` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`, ISO-8601 UTC)
- `updated_at` (`TEXT NOT NULL`, ISO-8601 UTC)
- **Indexes:** `ix_videos_sha256`, `ix_videos_role_created_at`, `ix_videos_source_path`

### 2. `video_assets`
Tracks derived local filesystem artifacts belonging to a video (thumbnails, normalized preview clips, extracted audio WAV, etc.).
- `id` (`TEXT PRIMARY KEY`)
- `video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `asset_type` (`TEXT NOT NULL`, e.g., `'thumbnail'`, `'preview_proxy'`, `'normalized_audio'`, `'waveform'`)
- `relative_path` (`TEXT NOT NULL`)
- `file_size_bytes` (`INTEGER NOT NULL`)
- `sha256_checksum` (`TEXT NOT NULL`)
- `mime_type` (`TEXT NOT NULL`)
- `width` (`INTEGER NULL`), `height` (`INTEGER NULL`)
- `created_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_video_assets_video_type`

### 3. `video_metadata`
One-to-one technical media metadata extracted via FFprobe.
- `video_id` (`TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE`)
- `duration_seconds` (`REAL NULL`)
- `width` (`INTEGER NULL`), `height` (`INTEGER NULL`)
- `fps` (`REAL NULL`)
- `video_codec` (`TEXT NULL`)
- `video_profile` (`TEXT NULL`)
- `pixel_format` (`TEXT NULL`)
- `audio_codec` (`TEXT NULL`)
- `audio_sample_rate` (`INTEGER NULL`)
- `audio_channels` (`INTEGER NULL`)
- `bitrate_bps` (`INTEGER NULL`)
- `stream_count` (`INTEGER NOT NULL DEFAULT 0`)
- `video_stream_count` (`INTEGER NOT NULL DEFAULT 0`)
- `audio_stream_count` (`INTEGER NOT NULL DEFAULT 0`)
- `has_audio` (`INTEGER NOT NULL DEFAULT 0`)
- `creation_time_utc` (`TEXT NULL`)
- `ffprobe_version` (`TEXT NULL`)
- `raw_tags_json` (`TEXT NULL`) — sanitized container metadata tags only (small JSON)
- `extracted_at` (`TEXT NOT NULL`)

### 4. `scan_jobs`
Persisted processing job records implementing the 13-state lifecycle machine.
- `id` (`TEXT PRIMARY KEY`)
- `video_id` (`TEXT NULL REFERENCES videos(id) ON DELETE SET NULL`)
- `job_type` (`TEXT NOT NULL`, `CHECK (job_type IN ('import_metadata', 'index_reference', 'analyze_video', 'batch_analyze', 'reindex_library'))`)
- `status` (`TEXT NOT NULL`, `CHECK (status IN ('QUEUED','INITIALIZING','EXTRACTING_METADATA','EXTRACTING_FRAMES','DETECTING_SCENES','GENERATING_EMBEDDINGS','ANALYZING_AUDIO','SEARCHING_REFERENCES','MATCHING_SEGMENTS','GENERATING_REPORT','COMPLETED','FAILED','CANCELLED'))`)
- `profile` (`TEXT NOT NULL`, `CHECK (profile IN ('eco', 'balanced', 'performance'))`)
- `progress_percent` (`REAL NOT NULL DEFAULT 0.0`)
- `current_step_message` (`TEXT NULL`)
- `correlation_id` (`TEXT NOT NULL`)
- `config_json` (`TEXT NOT NULL DEFAULT '{}'`)
- `error_code` (`TEXT NULL`)
- `error_message` (`TEXT NULL`)
- `recoverable` (`INTEGER NOT NULL DEFAULT 0`)
- `retry_of_job_id` (`TEXT NULL REFERENCES scan_jobs(id) ON DELETE SET NULL`)
- `started_at` (`TEXT NULL`), `completed_at` (`TEXT NULL`), `created_at` (`TEXT NOT NULL`), `updated_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_scan_jobs_status_created_at`, `ix_scan_jobs_video_id`

### 5. `scan_job_events`
Append-only audit log of every state transition, progress checkpoint, warning, and error for a job.
- `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- `job_id` (`TEXT NOT NULL REFERENCES scan_jobs(id) ON DELETE CASCADE`)
- `from_status` (`TEXT NULL`)
- `to_status` (`TEXT NOT NULL`)
- `level` (`TEXT NOT NULL`, `CHECK (level IN ('info', 'warning', 'error'))`)
- `message` (`TEXT NOT NULL`)
- `progress_percent` (`REAL NOT NULL DEFAULT 0.0`)
- `details_json` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_scan_job_events_job_id_id`

### 6. `scenes`
Detected shot/scene boundaries from PySceneDetect (M3).
- `id` (`TEXT PRIMARY KEY`)
- `video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `scene_index` (`INTEGER NOT NULL`)
- `start_time_sec` (`REAL NOT NULL`), `end_time_sec` (`REAL NOT NULL`)
- `start_frame` (`INTEGER NOT NULL`), `end_frame` (`INTEGER NOT NULL`)
- `detector_name` (`TEXT NOT NULL`), `detector_params_json` (`TEXT NOT NULL DEFAULT '{}'`)
- `created_at` (`TEXT NOT NULL`)
- **Unique:** `(video_id, scene_index)`

### 7. `extracted_frames`
Metadata and file pointers for extracted representative keyframes (M2/M3).
- `id` (`TEXT PRIMARY KEY`)
- `video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `scene_id` (`TEXT NULL REFERENCES scenes(id) ON DELETE SET NULL`)
- `frame_index` (`INTEGER NOT NULL`)
- `timestamp_sec` (`REAL NOT NULL`)
- `extraction_mode` (`TEXT NOT NULL`, `CHECK (extraction_mode IN ('fixed', 'scene', 'adaptive', 'high_accuracy'))`)
- `width` (`INTEGER NOT NULL`), `height` (`INTEGER NOT NULL`)
- `relative_path` (`TEXT NOT NULL`)
- `sha256_checksum` (`TEXT NOT NULL`)
- `is_representative` (`INTEGER NOT NULL DEFAULT 1`)
- `created_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_extracted_frames_video_ts`, `ix_extracted_frames_sha256`

### 8. `frame_fingerprints`
Inexpensive perceptual hashes and compact visual descriptors for pre-filtering (M4).
- `id` (`TEXT PRIMARY KEY`)
- `frame_id` (`TEXT NOT NULL UNIQUE REFERENCES extracted_frames(id) ON DELETE CASCADE`)
- `phash_hex` (`TEXT NOT NULL`)
- `dhash_hex` (`TEXT NOT NULL`)
- `color_hist_blob` (`BLOB NULL`) — compact quantized float32/uint16 binary histogram (not JSON)
- `algorithm_version` (`TEXT NOT NULL`)
- `created_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_frame_fingerprints_phash`, `ix_frame_fingerprints_dhash`

### 9. `frame_embeddings`
Pointer table mapping each frame + model version to its vector entry inside an external binary tensor file / vector index (never stored as JSON arrays in SQLite) (M4/M5).
- `id` (`TEXT PRIMARY KEY`)
- `frame_id` (`TEXT NOT NULL REFERENCES extracted_frames(id) ON DELETE CASCADE`)
- `model_version_id` (`TEXT NOT NULL REFERENCES model_versions(id) ON DELETE RESTRICT`)
- `index_version_id` (`TEXT NULL REFERENCES index_versions(id) ON DELETE SET NULL`)
- `vector_key` (`INTEGER NOT NULL`) — 64-bit integer key inside USearch / external memmap file
- `embedding_dim` (`INTEGER NOT NULL`)
- `dtype` (`TEXT NOT NULL`, e.g., `'float16'`, `'float32'`)
- `storage_relative_path` (`TEXT NOT NULL`)
- `storage_offset_bytes` (`INTEGER NOT NULL`)
- `l2_norm` (`REAL NOT NULL`)
- `created_at` (`TEXT NOT NULL`)
- **Unique:** `(frame_id, model_version_id)`

### 10. `audio_assets`
Normalized audio tracks extracted from videos or imported directly as audio references (M6).
- `id` (`TEXT PRIMARY KEY`)
- `video_id` (`TEXT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `role` (`TEXT NOT NULL`, `CHECK (role IN ('query', 'reference'))`)
- `display_name` (`TEXT NOT NULL`)
- `source_path` (`TEXT NOT NULL`)
- `normalized_relative_path` (`TEXT NULL`)
- `duration_seconds` (`REAL NULL`)
- `sample_rate` (`INTEGER NOT NULL DEFAULT 11025`)
- `channels` (`INTEGER NOT NULL DEFAULT 1`)
- `sha256_checksum` (`TEXT NOT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 11. `audio_fingerprints`
Raw 32-bit audio sub-fingerprint binaries stored compactly as `BLOB`s with strict algorithm version isolation (M6 — Active).
- `id` (`TEXT PRIMARY KEY`)
- `audio_asset_id` (`TEXT NOT NULL REFERENCES audio_assets(id) ON DELETE CASCADE`)
- `algorithm` (`TEXT NOT NULL`, `'chromaprint_fpcalc_v2'` primary or `'chroma_subfp_v1'` pure-NumPy fallback)
- `duration_seconds` (`REAL NOT NULL`)
- `subfingerprint_count` (`INTEGER NOT NULL`)
- `raw_fingerprint_blob` (`BLOB NOT NULL`) — packed `<u4` little-endian `uint32` array (silent patches zero-masked)
- `encoded_fingerprint` (`TEXT NULL`) — optional compressed Chromaprint string for opt-in M9 AcoustID lookup
- `created_at` (`TEXT NOT NULL`)
- **Indexes:** `ix_audio_fingerprints_asset_id`, `ux_audio_fingerprints_asset_algo` (`UNIQUE(audio_asset_id, algorithm)` added in `0002_collection_audio_assets`)

### 12. `reference_collections`
Logical user-created folders/groups for organizing local reference videos and standalone audio tracks (M5/M6 — Active).
- `id` (`TEXT PRIMARY KEY`)
- `name` (`TEXT NOT NULL UNIQUE`)
- `description` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`), `updated_at` (`TEXT NOT NULL`)

### 13. `collection_videos`
Many-to-many membership join table between `reference_collections` and `videos`.
- `collection_id` (`TEXT NOT NULL REFERENCES reference_collections(id) ON DELETE CASCADE`)
- `video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `added_at` (`TEXT NOT NULL`)
- **Primary Key:** `(collection_id, video_id)`

### 13b. `collection_audio_assets` *(Added in `0002_collection_audio_assets`, M6)*
Many-to-many membership join table between `reference_collections` and standalone `audio_assets`.
- `collection_id` (`TEXT NOT NULL REFERENCES reference_collections(id) ON DELETE CASCADE`)
- `audio_asset_id` (`TEXT NOT NULL REFERENCES audio_assets(id) ON DELETE CASCADE`)
- `added_at` (`TEXT NOT NULL`)
- **Primary Key:** `(collection_id, audio_asset_id)`
- **Indexes:** `ix_collection_audio_assets_asset_id`

### 14. `matches`
Top-level comparison pairing between a query video and a matched reference video or audio asset within a scan job (M4–M8).
- `id` (`TEXT PRIMARY KEY`)
- `scan_job_id` (`TEXT NOT NULL REFERENCES scan_jobs(id) ON DELETE CASCADE`)
- `query_video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `reference_video_id` (`TEXT NULL REFERENCES videos(id) ON DELETE SET NULL`)
- `reference_audio_id` (`TEXT NULL REFERENCES audio_assets(id) ON DELETE SET NULL`)
- `risk_category` (`TEXT NOT NULL`, `CHECK (risk_category IN ('LOW', 'MEDIUM', 'HIGH', 'REVIEW_REQUIRED'))`)
- `visual_similarity_score` (`REAL NULL`)
- `audio_similarity_score` (`REAL NULL`)
- `matched_duration_sec` (`REAL NOT NULL DEFAULT 0.0`)
- `coverage_ratio` (`REAL NOT NULL DEFAULT 0.0`)
- `summary` (`TEXT NOT NULL`)
- `review_notes` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 15. `match_segments`
Temporally aligned time intervals linking query timestamps to candidate reference timestamps (M7).
- `id` (`TEXT PRIMARY KEY`)
- `match_id` (`TEXT NOT NULL REFERENCES matches(id) ON DELETE CASCADE`)
- `modality` (`TEXT NOT NULL`, `CHECK (modality IN ('visual', 'audio', 'multimodal'))`)
- `query_start_sec` (`REAL NOT NULL`), `query_end_sec` (`REAL NOT NULL`)
- `ref_start_sec` (`REAL NOT NULL`), `ref_end_sec` (`REAL NOT NULL`)
- `matched_duration_sec` (`REAL NOT NULL`)
- `supporting_frame_count` (`INTEGER NOT NULL DEFAULT 0`)
- `confidence_score` (`REAL NOT NULL`)
- `transformation_indicators_json` (`TEXT NOT NULL DEFAULT '[]'`) — e.g. `["mirrored", "cropped", "speed_1.25x"]`
- `created_at` (`TEXT NOT NULL`)

### 16. `match_evidence`
Granular, explainable evidence rows backing each `match_segment` (never opaque black-box percentages) (M7/M8).
- `id` (`TEXT PRIMARY KEY`)
- `segment_id` (`TEXT NOT NULL REFERENCES match_segments(id) ON DELETE CASCADE`)
- `evidence_category` (`TEXT NOT NULL`, `CHECK (evidence_category IN ('exact_file','exact_frame','perceptual_frame','ai_visual','temporal_sequence','audio_fingerprint','potential_source','ownership','license'))`)
- `detection_method` (`TEXT NOT NULL`)
- `query_frame_id` (`TEXT NULL REFERENCES extracted_frames(id) ON DELETE SET NULL`)
- `reference_frame_id` (`TEXT NULL REFERENCES extracted_frames(id) ON DELETE SET NULL`)
- `metric_name` (`TEXT NOT NULL`), `metric_value` (`REAL NOT NULL`)
- `algorithm_version` (`TEXT NOT NULL`)
- `explanation` (`TEXT NOT NULL`)
- `limitations_note` (`TEXT NOT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 17. `source_candidates`
Optional external source discovery candidates (disabled by default; explicitly user-initiated in M9).
- `id` (`TEXT PRIMARY KEY`)
- `scan_job_id` (`TEXT NOT NULL REFERENCES scan_jobs(id) ON DELETE CASCADE`)
- `query_video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `provider` (`TEXT NOT NULL`, e.g., `'youtube_data_api'`, `'user_url'`, `'manual_reverse_image'`, `'acoustid'`)
- `source_url` (`TEXT NOT NULL`)
- `title` (`TEXT NULL`), `channel_or_author` (`TEXT NULL`)
- `published_at` (`TEXT NULL`)
- `verification_status` (`TEXT NOT NULL`, `CHECK (verification_status IN ('unverified', 'user_confirmed', 'dismissed'))`)
- `evidence_notes` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 18. `reports`
Generated investigation reports (JSON summary + optional exported PDF path) including explicit scan scope & limitations (M8).
- `id` (`TEXT PRIMARY KEY`)
- `scan_job_id` (`TEXT NOT NULL REFERENCES scan_jobs(id) ON DELETE CASCADE`)
- `video_id` (`TEXT NOT NULL REFERENCES videos(id) ON DELETE CASCADE`)
- `overall_risk` (`TEXT NOT NULL`, `CHECK (overall_risk IN ('LOW', 'MEDIUM', 'HIGH', 'REVIEW_REQUIRED'))`)
- `scan_scope` (`TEXT NOT NULL`, `CHECK (scan_scope IN ('local_only', 'local_and_online'))`)
- `references_searched_count` (`INTEGER NOT NULL DEFAULT 0`)
- `audio_checked` (`INTEGER NOT NULL DEFAULT 0`)
- `licensing_verified` (`INTEGER NOT NULL DEFAULT 0`)
- `summary_markdown` (`TEXT NOT NULL`)
- `limitations_json` (`TEXT NOT NULL`)
- `pdf_relative_path` (`TEXT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 19. `model_registry`
Catalog of supported local AI / hashing / fingerprinting models and their redistribution licenses (M4).
- `id` (`TEXT PRIMARY KEY`)
- `model_key` (`TEXT NOT NULL UNIQUE`, e.g., `'openclip-vit-b-32-vision'`)
- `display_name` (`TEXT NOT NULL`)
- `modality` (`TEXT NOT NULL`, `CHECK (modality IN ('visual', 'audio', 'scene'))`)
- `license_spdx` (`TEXT NOT NULL`)
- `commercial_allowed` (`INTEGER NOT NULL DEFAULT 1`)
- `embedding_dim` (`INTEGER NULL`)
- `description` (`TEXT NOT NULL`)
- `created_at` (`TEXT NOT NULL`)

### 20. `model_versions`
Installed or downloadable specific model artifacts with mandatory SHA-256 verification and runtime provider compatibility (M4).
- `id` (`TEXT PRIMARY KEY`)
- `model_id` (`TEXT NOT NULL REFERENCES model_registry(id) ON DELETE CASCADE`)
- `version_tag` (`TEXT NOT NULL`)
- `format` (`TEXT NOT NULL`, `CHECK (format IN ('onnx_fp32', 'onnx_fp16', 'onnx_int8', 'native'))`)
- `file_relative_path` (`TEXT NULL`)
- `file_size_bytes` (`INTEGER NULL`)
- `expected_sha256` (`TEXT NOT NULL`)
- `verified_sha256` (`TEXT NULL`)
- `install_status` (`TEXT NOT NULL`, `CHECK (install_status IN ('not_installed', 'downloading', 'installed', 'corrupted'))`)
- `supported_providers_json` (`TEXT NOT NULL DEFAULT '["CPUExecutionProvider"]'`)
- `created_at` (`TEXT NOT NULL`)
- **Unique:** `(model_id, version_tag, format)`

### 21. `application_settings`
Normalized persisted application settings with type tagging and timestamps.
- `key` (`TEXT PRIMARY KEY`)
- `value_json` (`TEXT NOT NULL`)
- `category` (`TEXT NOT NULL`, e.g., `'processing'`, `'privacy'`, `'storage'`, `'ui'`, `'discovery'`)
- `updated_at` (`TEXT NOT NULL`)

### 22. `index_versions`
Versioned local vector & audio index registry supporting incremental indexing, integrity verification, and safe upgrades without silent data loss (M5/M6).
- `id` (`TEXT PRIMARY KEY`)
- `index_type` (`TEXT NOT NULL`, `CHECK (index_type IN ('visual_vector', 'audio_subfingerprint'))`)
- `model_version_id` (`TEXT NULL REFERENCES model_versions(id) ON DELETE RESTRICT`)
- `schema_version` (`INTEGER NOT NULL DEFAULT 1`)
- `backend_engine` (`TEXT NOT NULL`, e.g., `'usearch'`, `'chromaprint_inverted'`)
- `relative_path` (`TEXT NOT NULL`)
- `entry_count` (`INTEGER NOT NULL DEFAULT 0`)
- `checksum_sha256` (`TEXT NULL`)
- `status` (`TEXT NOT NULL`, `CHECK (status IN ('active', 'building', 'stale', 'corrupted', 'archived'))`)
- `created_at` (`TEXT NOT NULL`), `updated_at` (`TEXT NOT NULL`)

---

## 3. Migration, Integrity & Backup Policy

1. **Migrations:** All schema changes are managed exclusively by Alembic revisions in `engine/alembic/versions/`. Startup runs `alembic upgrade head` inside a transactional pre-flight check after taking an automatic pre-migration backup whenever pending revisions exist.
2. **Referential Integrity:** Every SQLite connection runs a SQLAlchemy `connect` event listener executing `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, and `PRAGMA busy_timeout = 5000`.
3. **Backup & Recovery:** Backups use SQLite's online `Connection.backup()` API (safe while WAL connections are active) and run `PRAGMA integrity_check` before confirming backup success.
4. **Upgrade Preservation:** Upgrading Kakapo VG never wipes `kakapo_vg.db` or reference libraries; if a new AI model version is introduced, old `index_versions` remain intact while new embeddings are built incrementally.
