use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use reqwest::Method;
use serde::Deserialize;
use serde_json::{json, Value};
use tauri::State;

use crate::credentials::{CredentialProvider, CredentialStore, DiscoveryCredentialsStatus};
use crate::error::{CommandErrorPayload, KakapoVgError};
use crate::ipc::EngineClient;
use crate::security::{
    validate_external_https_url, validate_local_audio_path, validate_local_export_path,
    validate_local_frame_reveal_path, validate_local_model_path, validate_local_video_path,
};
use crate::sidecar::{SidecarManager, SidecarStatus};

const YOUTUBE_KEY_HEADER: &str = "X-KakapoVG-YouTube-Key";
const ACOUSTID_KEY_HEADER: &str = "X-KakapoVG-AcoustID-Key";

pub struct AppState {
    pub sidecar: SidecarManager,
    pub client: EngineClient,
    pub credentials: Arc<dyn CredentialStore>,
    pub resource_dir: Option<PathBuf>,
}

#[derive(Debug, Deserialize)]
pub struct ImportVideoArgs {
    pub source_path: String,
    pub role: String,
    pub display_name: Option<String>,
    pub notes: Option<String>,
    pub profile: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct ExtractFramesArgs {
    pub video_id: String,
    pub extraction_mode: Option<String>,
    pub profile: Option<String>,
    pub interval_seconds: Option<f64>,
    pub detector: Option<String>,
    pub sensitivity: Option<String>,
    pub min_scene_len_seconds: Option<f64>,
}

#[derive(Debug, Deserialize)]
pub struct DetectScenesArgs {
    pub video_id: String,
    pub detector: Option<String>,
    pub sensitivity: Option<String>,
    pub min_scene_len_seconds: Option<f64>,
    pub profile: Option<String>,
    pub extract_keyframes: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct StorageCleanupArgs {
    pub clean_temp: Option<bool>,
    pub clean_previews: Option<bool>,
    pub clean_orphan_artifacts: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct ImportModelArgs {
    pub model_version_id: String,
    pub source_path: String,
}

#[derive(Debug, Deserialize)]
pub struct EmbedVideoArgs {
    pub video_id: String,
    pub model_version_id: Option<String>,
    pub profile: Option<String>,
    pub recompute_fingerprints: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct CompareVideosArgs {
    pub query_video_id: String,
    pub target_video_id: String,
    pub model_version_id: Option<String>,
    pub max_pairs: Option<u32>,
}

#[derive(Debug, Deserialize)]
pub struct CreateCollectionArgs {
    pub name: String,
    pub description: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct UpdateCollectionArgs {
    pub collection_id: String,
    pub name: Option<String>,
    pub description: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct CollectionVideoArgs {
    pub collection_id: String,
    pub video_id: String,
}

#[derive(Debug, Deserialize)]
pub struct IndexVideoArgs {
    pub video_id: String,
    pub model_version_id: Option<String>,
    pub profile: Option<String>,
    pub force: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct RebuildIndexArgs {
    pub model_version_id: Option<String>,
    pub profile: Option<String>,
    pub embed_missing: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct LibrarySearchArgs {
    pub query_video_id: String,
    pub collection_id: Option<String>,
    pub model_version_id: Option<String>,
    pub top_k_per_frame: Option<u32>,
    pub max_results: Option<u32>,
    pub max_pairs_per_video: Option<u32>,
}

#[derive(Debug, Deserialize)]
pub struct ImportAudioArgs {
    pub source_path: String,
    pub display_name: Option<String>,
    pub collection_id: Option<String>,
    pub profile: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct CollectionAudioArgs {
    pub collection_id: String,
    pub audio_asset_id: String,
}

#[derive(Debug, Deserialize)]
pub struct AnalyzeVideoAudioArgs {
    pub video_id: String,
    pub profile: Option<String>,
    pub force: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct SearchVideoAudioArgs {
    pub video_id: String,
    pub collection_id: Option<String>,
    pub source_kind: Option<String>,
    pub min_segment_seconds: Option<f64>,
    pub max_results: Option<u32>,
}

#[derive(Debug, Deserialize)]
pub struct MatchSegmentsArgs {
    pub video_id: String,
    pub collection_id: Option<String>,
    pub profile: Option<String>,
    pub enable_mirror: Option<bool>,
    pub enable_crop: Option<bool>,
    pub enable_border_trim: Option<bool>,
    pub include_audio: Option<bool>,
    pub max_references: Option<u32>,
}

#[derive(Debug, Deserialize)]
pub struct UpdateReviewNotesArgs {
    pub match_id: String,
    pub review_notes: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct GenerateReportArgs {
    pub video_id: String,
    pub include_pdf: Option<bool>,
    pub licensing_verified: Option<bool>,
    pub licensing_note: Option<String>,
    pub collection_id: Option<String>,
    pub profile: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct ExportReportArgs {
    pub report_id: String,
    pub format: String,
    pub destination_path: String,
}

#[derive(Debug, Deserialize)]
pub struct BatchScanArgs {
    pub video_ids: Vec<String>,
    pub extraction_mode: Option<String>,
    pub profile: Option<String>,
    pub collection_id: Option<String>,
    pub enable_mirror: Option<bool>,
    pub enable_crop: Option<bool>,
    pub enable_border_trim: Option<bool>,
    pub include_audio: Option<bool>,
    pub generate_report: Option<bool>,
    pub include_pdf: Option<bool>,
}

#[derive(Debug, Deserialize)]
pub struct SetCredentialArgs {
    pub provider: String,
    pub api_key: String,
}

#[derive(Debug, Deserialize)]
pub struct SaveSourceCandidateArgs {
    pub video_id: String,
    pub scan_job_id: Option<String>,
    pub provider: String,
    pub source_url: String,
    pub title: Option<String>,
    pub channel_or_author: Option<String>,
    pub published_at: Option<String>,
    pub evidence_notes: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct InspectReferenceUrlArgs {
    pub video_id: String,
    pub url: String,
    pub fetch_metadata: Option<bool>,
    pub title: Option<String>,
    pub channel_or_author: Option<String>,
    pub evidence_notes: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct UpdateSourceCandidateArgs {
    pub candidate_id: String,
    pub verification_status: Option<String>,
    pub evidence_notes: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct YouTubeSearchArgs {
    pub video_id: String,
    pub query: String,
    pub max_results: Option<u32>,
    pub published_before: Option<String>,
    pub published_after: Option<String>,
}

#[derive(Debug, Deserialize)]
pub struct AcoustIdLookupArgs {
    pub video_id: String,
    pub min_score: Option<f64>,
}

fn validate_identifier(id: &str, label: &str) -> Result<(), CommandErrorPayload> {
    if id.is_empty()
        || id.len() > 64
        || !id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            format!("Invalid {label} identifier."),
        )));
    }
    Ok(())
}

async fn forward_to_engine(
    state: &State<'_, AppState>,
    method: Method,
    path: &str,
    body: Option<Value>,
    timeout: Duration,
) -> Result<Value, CommandErrorPayload> {
    forward_to_engine_with_headers(state, method, path, body, timeout, &[]).await
}

async fn forward_to_engine_with_headers(
    state: &State<'_, AppState>,
    method: Method,
    path: &str,
    body: Option<Value>,
    timeout: Duration,
    extra_headers: &[(&str, &str)],
) -> Result<Value, CommandErrorPayload> {
    let (port, token) = state
        .sidecar
        .ensure_running()
        .await
        .map_err(CommandErrorPayload::from)?;

    state
        .client
        .request_json_with_headers(port, &token, method, path, body, timeout, extra_headers)
        .await
        .map_err(CommandErrorPayload::from)
}

#[tauri::command]
pub async fn get_sidecar_status(state: State<'_, AppState>) -> Result<SidecarStatus, CommandErrorPayload> {
    Ok(state.sidecar.status().await)
}

#[tauri::command]
pub async fn restart_sidecar(state: State<'_, AppState>) -> Result<SidecarStatus, CommandErrorPayload> {
    state
        .sidecar
        .restart(&state.client)
        .await
        .map_err(CommandErrorPayload::from)
}

#[tauri::command]
pub async fn get_health(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/health", None, Duration::from_secs(5)).await
}

#[tauri::command]
pub async fn get_diagnostics(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/diagnostics", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn get_dashboard_stats(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/dashboard/stats", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn import_video(
    state: State<'_, AppState>,
    args: ImportVideoArgs,
) -> Result<Value, CommandErrorPayload> {
    let canonical = validate_local_video_path(&args.source_path)
        .map_err(CommandErrorPayload::from)?;

    let body = json!({
        "source_path": canonical.to_string_lossy(),
        "role": args.role,
        "display_name": args.display_name,
        "notes": args.notes,
        "profile": args.profile.unwrap_or_else(|| "balanced".to_string()),
    });

    forward_to_engine(
        &state,
        Method::POST,
        "/v1/videos/import",
        Some(body),
        Duration::from_secs(120),
    )
    .await
}

#[tauri::command]
pub async fn list_videos(
    state: State<'_, AppState>,
    role: Option<String>,
    collection_id: Option<String>,
    duplicates_only: Option<bool>,
    search: Option<String>,
) -> Result<Value, CommandErrorPayload> {
    let mut query_parts: Vec<String> = Vec::new();
    if let Some(r) = role.filter(|v| v == "query" || v == "reference") {
        query_parts.push(format!("role={r}"));
    }
    if let Some(cid) = collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        query_parts.push(format!("collection_id={cid}"));
    }
    if duplicates_only == Some(true) {
        query_parts.push("duplicates_only=true".to_string());
    }
    if let Some(s) = search.filter(|v| !v.trim().is_empty()) {
        let encoded: String = s
            .bytes()
            .map(|b| match b {
                b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                    (b as char).to_string()
                }
                _ => format!("%{b:02X}"),
            })
            .collect();
        query_parts.push(format!("search={encoded}"));
    }
    let path = if query_parts.is_empty() {
        "/v1/videos".to_string()
    } else {
        format!("/v1/videos?{}", query_parts.join("&"))
    };
    forward_to_engine(&state, Method::GET, &path, None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn get_video(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    if video_id.is_empty() || !video_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Invalid video identifier.".to_string(),
        )));
    }
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/videos/{video_id}"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn delete_video(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    if video_id.is_empty() || !video_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Invalid video identifier.".to_string(),
        )));
    }
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/videos/{video_id}"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn list_jobs(
    state: State<'_, AppState>,
    status: Option<String>,
) -> Result<Value, CommandErrorPayload> {
    let path = match status.filter(|s| s.chars().all(|c| c.is_ascii_uppercase() || c == '_')) {
        Some(s) => format!("/v1/jobs?status={s}"),
        None => "/v1/jobs".to_string(),
    };
    forward_to_engine(&state, Method::GET, &path, None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn get_job(
    state: State<'_, AppState>,
    job_id: String,
) -> Result<Value, CommandErrorPayload> {
    if job_id.is_empty() || !job_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Invalid job identifier.".to_string(),
        )));
    }
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/jobs/{job_id}"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn cancel_job(
    state: State<'_, AppState>,
    job_id: String,
) -> Result<Value, CommandErrorPayload> {
    if job_id.is_empty() || !job_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Invalid job identifier.".to_string(),
        )));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/jobs/{job_id}/cancel"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn retry_job(
    state: State<'_, AppState>,
    job_id: String,
) -> Result<Value, CommandErrorPayload> {
    if job_id.is_empty() || !job_id.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Invalid job identifier.".to_string(),
        )));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/jobs/{job_id}/retry"),
        None,
        Duration::from_secs(120),
    )
    .await
}

#[tauri::command]
pub async fn get_settings(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/settings", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn update_settings(
    state: State<'_, AppState>,
    updates: Value,
) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(
        &state,
        Method::PUT,
        "/v1/settings",
        Some(json!({ "updates": updates })),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn backup_database(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/database/backup",
        None,
        Duration::from_secs(30),
    )
    .await
}

#[tauri::command]
pub async fn extract_video_frames(
    state: State<'_, AppState>,
    args: ExtractFramesArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    body.insert(
        "extraction_mode".to_string(),
        json!(args.extraction_mode.unwrap_or_else(|| "scene".to_string())),
    );
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(interval) = args.interval_seconds {
        body.insert("interval_seconds".to_string(), json!(interval));
    }
    if let Some(detector) = args.detector {
        body.insert("detector".to_string(), json!(detector));
    }
    if let Some(sensitivity) = args.sensitivity {
        body.insert("sensitivity".to_string(), json!(sensitivity));
    }
    if let Some(min_scene) = args.min_scene_len_seconds {
        body.insert("min_scene_len_seconds".to_string(), json!(min_scene));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/extract-frames", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn detect_video_scenes(
    state: State<'_, AppState>,
    args: DetectScenesArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(detector) = args.detector {
        body.insert("detector".to_string(), json!(detector));
    }
    if let Some(sensitivity) = args.sensitivity {
        body.insert("sensitivity".to_string(), json!(sensitivity));
    }
    if let Some(min_scene) = args.min_scene_len_seconds {
        body.insert("min_scene_len_seconds".to_string(), json!(min_scene));
    }
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(extract_kf) = args.extract_keyframes {
        body.insert("extract_keyframes".to_string(), json!(extract_kf));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/detect-scenes", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn list_video_scenes(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/videos/{video_id}/scenes"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn list_video_frames(
    state: State<'_, AppState>,
    video_id: String,
    scene_id: Option<String>,
    limit: Option<u32>,
    offset: Option<u32>,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    let mut query: Vec<String> = Vec::new();
    if let Some(sid) = scene_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&sid, "scene")?;
        query.push(format!("scene_id={sid}"));
    }
    if let Some(l) = limit {
        query.push(format!("limit={}", l.clamp(1, 1000)));
    }
    if let Some(o) = offset {
        query.push(format!("offset={o}"));
    }
    let path = if query.is_empty() {
        format!("/v1/videos/{video_id}/frames")
    } else {
        format!("/v1/videos/{video_id}/frames?{}", query.join("&"))
    };
    forward_to_engine(&state, Method::GET, &path, None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn generate_preview_proxy(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{video_id}/preview-proxy"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn get_storage_summary(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(
        &state,
        Method::GET,
        "/v1/storage/summary",
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn cleanup_storage(
    state: State<'_, AppState>,
    args: Option<StorageCleanupArgs>,
) -> Result<Value, CommandErrorPayload> {
    let payload = args.unwrap_or(StorageCleanupArgs {
        clean_temp: Some(true),
        clean_previews: Some(false),
        clean_orphan_artifacts: Some(false),
    });
    let body = json!({
        "clean_temp": payload.clean_temp.unwrap_or(true),
        "clean_previews": payload.clean_previews.unwrap_or(false),
        "clean_orphan_artifacts": payload.clean_orphan_artifacts.unwrap_or(false),
    });
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/storage/cleanup",
        Some(body),
        Duration::from_secs(30),
    )
    .await
}

#[tauri::command]
pub async fn list_models(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/models", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn download_model(
    state: State<'_, AppState>,
    model_version_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&model_version_id, "model version")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/models/{model_version_id}/download"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn cancel_model_download(
    state: State<'_, AppState>,
    model_version_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&model_version_id, "model version")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/models/{model_version_id}/cancel"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn import_model_file(
    state: State<'_, AppState>,
    args: ImportModelArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.model_version_id, "model version")?;
    let canonical =
        validate_local_model_path(&args.source_path).map_err(CommandErrorPayload::from)?;
    let body = json!({
        "source_path": canonical.to_string_lossy(),
    });
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/models/{}/import", args.model_version_id),
        Some(body),
        Duration::from_secs(120),
    )
    .await
}

#[tauri::command]
pub async fn activate_model(
    state: State<'_, AppState>,
    model_version_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&model_version_id, "model version")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/models/{model_version_id}/activate"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn delete_model(
    state: State<'_, AppState>,
    model_version_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&model_version_id, "model version")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/models/{model_version_id}"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn embed_video_frames(
    state: State<'_, AppState>,
    args: EmbedVideoArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(mv_id) = args.model_version_id {
        validate_identifier(&mv_id, "model version")?;
        body.insert("model_version_id".to_string(), json!(mv_id));
    }
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(recompute) = args.recompute_fingerprints {
        body.insert("recompute_fingerprints".to_string(), json!(recompute));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/embed", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn compare_videos(
    state: State<'_, AppState>,
    args: CompareVideosArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.query_video_id, "query video")?;
    validate_identifier(&args.target_video_id, "target video")?;
    let mut body = serde_json::Map::new();
    body.insert("query_video_id".to_string(), json!(args.query_video_id));
    body.insert("target_video_id".to_string(), json!(args.target_video_id));
    if let Some(mv_id) = args.model_version_id {
        validate_identifier(&mv_id, "model version")?;
        body.insert("model_version_id".to_string(), json!(mv_id));
    }
    if let Some(max_pairs) = args.max_pairs {
        body.insert("max_pairs".to_string(), json!(max_pairs.clamp(1, 100)));
    }
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/videos/compare",
        Some(Value::Object(body)),
        Duration::from_secs(60),
    )
    .await
}

#[tauri::command]
pub async fn list_collections(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/collections", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn create_collection(
    state: State<'_, AppState>,
    args: CreateCollectionArgs,
) -> Result<Value, CommandErrorPayload> {
    let body = json!({
        "name": args.name,
        "description": args.description,
    });
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/collections",
        Some(body),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn update_collection(
    state: State<'_, AppState>,
    args: UpdateCollectionArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.collection_id, "collection")?;
    let mut body = serde_json::Map::new();
    if let Some(name) = args.name {
        body.insert("name".to_string(), json!(name));
    }
    if let Some(desc) = args.description {
        body.insert("description".to_string(), json!(desc));
    }
    forward_to_engine(
        &state,
        Method::PATCH,
        &format!("/v1/collections/{}", args.collection_id),
        Some(Value::Object(body)),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn delete_collection(
    state: State<'_, AppState>,
    collection_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&collection_id, "collection")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/collections/{collection_id}"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn add_video_to_collection(
    state: State<'_, AppState>,
    args: CollectionVideoArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.collection_id, "collection")?;
    validate_identifier(&args.video_id, "video")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/collections/{}/videos", args.collection_id),
        Some(json!({ "video_id": args.video_id })),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn remove_video_from_collection(
    state: State<'_, AppState>,
    args: CollectionVideoArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.collection_id, "collection")?;
    validate_identifier(&args.video_id, "video")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/collections/{}/videos/{}", args.collection_id, args.video_id),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn get_index_status(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::GET, "/v1/index/status", None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn verify_index(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::POST, "/v1/index/verify", None, Duration::from_secs(30))
        .await
}

#[tauri::command]
pub async fn backup_index(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    forward_to_engine(&state, Method::POST, "/v1/index/backup", None, Duration::from_secs(30))
        .await
}

#[tauri::command]
pub async fn rebuild_index(
    state: State<'_, AppState>,
    args: Option<RebuildIndexArgs>,
) -> Result<Value, CommandErrorPayload> {
    let mut body = serde_json::Map::new();
    if let Some(payload) = args {
        if let Some(mv_id) = payload.model_version_id {
            validate_identifier(&mv_id, "model version")?;
            body.insert("model_version_id".to_string(), json!(mv_id));
        }
        if let Some(profile) = payload.profile {
            body.insert("profile".to_string(), json!(profile));
        }
        if let Some(embed_missing) = payload.embed_missing {
            body.insert("embed_missing".to_string(), json!(embed_missing));
        }
    }
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/index/rebuild",
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn index_reference_video(
    state: State<'_, AppState>,
    args: IndexVideoArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(mv_id) = args.model_version_id {
        validate_identifier(&mv_id, "model version")?;
        body.insert("model_version_id".to_string(), json!(mv_id));
    }
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(force) = args.force {
        body.insert("force".to_string(), json!(force));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/index", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn search_reference_library(
    state: State<'_, AppState>,
    args: LibrarySearchArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.query_video_id, "query video")?;
    let mut body = serde_json::Map::new();
    body.insert("query_video_id".to_string(), json!(args.query_video_id));
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(mv_id) = args.model_version_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&mv_id, "model version")?;
        body.insert("model_version_id".to_string(), json!(mv_id));
    }
    if let Some(k) = args.top_k_per_frame {
        body.insert("top_k_per_frame".to_string(), json!(k.clamp(1, 50)));
    }
    if let Some(m) = args.max_results {
        body.insert("max_results".to_string(), json!(m.clamp(1, 50)));
    }
    if let Some(p) = args.max_pairs_per_video {
        body.insert("max_pairs_per_video".to_string(), json!(p.clamp(1, 20)));
    }
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/library/search",
        Some(Value::Object(body)),
        Duration::from_secs(60),
    )
    .await
}

#[tauri::command]
pub async fn import_audio_reference(
    state: State<'_, AppState>,
    args: ImportAudioArgs,
) -> Result<Value, CommandErrorPayload> {
    let canonical =
        validate_local_audio_path(&args.source_path).map_err(CommandErrorPayload::from)?;
    let mut body = serde_json::Map::new();
    body.insert(
        "source_path".to_string(),
        json!(canonical.to_string_lossy().to_string()),
    );
    if let Some(name) = args.display_name {
        body.insert("display_name".to_string(), json!(name));
    }
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }

    forward_to_engine(
        &state,
        Method::POST,
        "/v1/audio/import",
        Some(Value::Object(body)),
        Duration::from_secs(180),
    )
    .await
}

#[tauri::command]
pub async fn list_audio_assets(
    state: State<'_, AppState>,
    role: Option<String>,
    source_kind: Option<String>,
    collection_id: Option<String>,
    search: Option<String>,
) -> Result<Value, CommandErrorPayload> {
    let mut query_parts: Vec<String> = Vec::new();
    if let Some(r) = role.filter(|v| v == "query" || v == "reference") {
        query_parts.push(format!("role={r}"));
    }
    if let Some(sk) = source_kind.filter(|v| v == "all" || v == "standalone" || v == "video") {
        query_parts.push(format!("source_kind={sk}"));
    }
    if let Some(cid) = collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        query_parts.push(format!("collection_id={cid}"));
    }
    if let Some(s) = search.filter(|v| !v.trim().is_empty()) {
        let encoded: String = s
            .bytes()
            .map(|b| match b {
                b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                    (b as char).to_string()
                }
                _ => format!("%{b:02X}"),
            })
            .collect();
        query_parts.push(format!("search={encoded}"));
    }
    let path = if query_parts.is_empty() {
        "/v1/audio".to_string()
    } else {
        format!("/v1/audio?{}", query_parts.join("&"))
    };
    forward_to_engine(&state, Method::GET, &path, None, Duration::from_secs(10)).await
}

#[tauri::command]
pub async fn delete_audio_asset(
    state: State<'_, AppState>,
    audio_asset_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&audio_asset_id, "audio asset")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/audio/{audio_asset_id}"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn add_audio_to_collection(
    state: State<'_, AppState>,
    args: CollectionAudioArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.collection_id, "collection")?;
    validate_identifier(&args.audio_asset_id, "audio asset")?;
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/collections/{}/audio", args.collection_id),
        Some(json!({ "audio_asset_id": args.audio_asset_id })),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn remove_audio_from_collection(
    state: State<'_, AppState>,
    args: CollectionAudioArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.collection_id, "collection")?;
    validate_identifier(&args.audio_asset_id, "audio asset")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!(
            "/v1/collections/{}/audio/{}",
            args.collection_id, args.audio_asset_id
        ),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn analyze_video_audio(
    state: State<'_, AppState>,
    args: AnalyzeVideoAudioArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(profile) = args.profile {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(force) = args.force {
        body.insert("force".to_string(), json!(force));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/analyze-audio", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn search_video_audio(
    state: State<'_, AppState>,
    args: SearchVideoAudioArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(sk) = args
        .source_kind
        .filter(|v| v == "all" || v == "standalone" || v == "video")
    {
        body.insert("source_kind".to_string(), json!(sk));
    }
    if let Some(min_sec) = args.min_segment_seconds {
        if min_sec.is_finite() {
            body.insert(
                "min_segment_seconds".to_string(),
                json!(min_sec.clamp(1.0, 30.0)),
            );
        }
    }
    if let Some(max_res) = args.max_results {
        body.insert("max_results".to_string(), json!(max_res.clamp(1, 50)));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/search-audio", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(60),
    )
    .await
}

#[tauri::command]
pub async fn start_segment_matching(
    state: State<'_, AppState>,
    args: MatchSegmentsArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(profile) = args
        .profile
        .filter(|v| v == "eco" || v == "balanced" || v == "performance")
    {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(mirror) = args.enable_mirror {
        body.insert("enable_mirror".to_string(), json!(mirror));
    }
    if let Some(crop) = args.enable_crop {
        body.insert("enable_crop".to_string(), json!(crop));
    }
    if let Some(trim) = args.enable_border_trim {
        body.insert("enable_border_trim".to_string(), json!(trim));
    }
    if let Some(include_audio) = args.include_audio {
        body.insert("include_audio".to_string(), json!(include_audio));
    }
    if let Some(max_refs) = args.max_references {
        body.insert("max_references".to_string(), json!(max_refs.clamp(1, 50)));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/match-segments", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn list_video_matches(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/videos/{video_id}/matches"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn clear_video_matches(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/videos/{video_id}/matches"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn update_match_review_notes(
    state: State<'_, AppState>,
    args: UpdateReviewNotesArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.match_id, "match")?;
    let body = json!({
        "review_notes": args.review_notes,
    });
    forward_to_engine(
        &state,
        Method::PATCH,
        &format!("/v1/matches/{}/review-notes", args.match_id),
        Some(body),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn generate_video_report(
    state: State<'_, AppState>,
    args: GenerateReportArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let mut body = serde_json::Map::new();
    if let Some(include_pdf) = args.include_pdf {
        body.insert("include_pdf".to_string(), json!(include_pdf));
    }
    if let Some(lic) = args.licensing_verified {
        body.insert("licensing_verified".to_string(), json!(lic));
    }
    if let Some(note) = args.licensing_note {
        body.insert("licensing_note".to_string(), json!(note));
    }
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(profile) = args
        .profile
        .filter(|v| v == "eco" || v == "balanced" || v == "performance")
    {
        body.insert("profile".to_string(), json!(profile));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/reports", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn list_reports(
    state: State<'_, AppState>,
    video_id: Option<String>,
    risk: Option<String>,
) -> Result<Value, CommandErrorPayload> {
    let mut query: Vec<String> = Vec::new();
    if let Some(vid) = video_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&vid, "video")?;
        query.push(format!("video_id={vid}"));
    }
    if let Some(r) =
        risk.filter(|v| v == "LOW" || v == "MEDIUM" || v == "HIGH" || v == "REVIEW_REQUIRED")
    {
        query.push(format!("risk={r}"));
    }
    let path = if query.is_empty() {
        "/v1/reports".to_string()
    } else {
        format!("/v1/reports?{}", query.join("&"))
    };
    forward_to_engine(&state, Method::GET, &path, None, Duration::from_secs(15)).await
}

#[tauri::command]
pub async fn get_report(
    state: State<'_, AppState>,
    report_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&report_id, "report")?;
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/reports/{report_id}"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn delete_report(
    state: State<'_, AppState>,
    report_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&report_id, "report")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/reports/{report_id}"),
        None,
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn export_report_file(
    state: State<'_, AppState>,
    args: ExportReportArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.report_id, "report")?;
    let fmt = args.format.as_str();
    let expected_ext = match fmt {
        "pdf" => "pdf",
        "markdown" => "md",
        _ => {
            return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
                "Report export format must be 'pdf' or 'markdown'.".to_string(),
            )))
        }
    };

    let dest_path = validate_local_export_path(&args.destination_path, expected_ext)
        .map_err(CommandErrorPayload::from)?;

    let mut tmp_name = dest_path
        .file_name()
        .map(|n| n.to_os_string())
        .unwrap_or_default();
    tmp_name.push(".kakapo_tmp");
    let tmp_path = dest_path.with_file_name(tmp_name);

    let size_bytes: u64 = if fmt == "pdf" {
        let env = forward_to_engine(
            &state,
            Method::GET,
            &format!("/v1/reports/{}/resolve-pdf", args.report_id),
            None,
            Duration::from_secs(15),
        )
        .await?;
        let ok = env.get("ok").and_then(Value::as_bool).unwrap_or(false);
        if !ok {
            let msg = env
                .pointer("/error/message")
                .and_then(Value::as_str)
                .unwrap_or("Unable to resolve local report PDF.");
            return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
                msg.to_string(),
            )));
        }
        let src_str = env
            .pointer("/data/file_path")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                CommandErrorPayload::from(KakapoVgError::InvalidPath(
                    "Report PDF path was not returned by engine.".to_string(),
                ))
            })?;
        let src_canonical = std::fs::canonicalize(src_str).map_err(|_| {
            CommandErrorPayload::from(KakapoVgError::InvalidPath(
                "Generated report PDF file could not be read.".to_string(),
            ))
        })?;
        let copied = std::fs::copy(&src_canonical, &tmp_path).map_err(|e| {
            let _ = std::fs::remove_file(&tmp_path);
            CommandErrorPayload::from(KakapoVgError::InvalidPath(format!(
                "Failed to write exported PDF: {e}"
            )))
        })?;
        std::fs::rename(&tmp_path, &dest_path).map_err(|e| {
            let _ = std::fs::remove_file(&tmp_path);
            CommandErrorPayload::from(KakapoVgError::InvalidPath(format!(
                "Failed to finalize exported PDF: {e}"
            )))
        })?;
        copied
    } else {
        let env = forward_to_engine(
            &state,
            Method::GET,
            &format!("/v1/reports/{}", args.report_id),
            None,
            Duration::from_secs(15),
        )
        .await?;
        let ok = env.get("ok").and_then(Value::as_bool).unwrap_or(false);
        if !ok {
            let msg = env
                .pointer("/error/message")
                .and_then(Value::as_str)
                .unwrap_or("Unable to load report Markdown.");
            return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
                msg.to_string(),
            )));
        }
        let md_text = env
            .pointer("/data/summary_markdown")
            .and_then(Value::as_str)
            .ok_or_else(|| {
                CommandErrorPayload::from(KakapoVgError::InvalidPath(
                    "Report Markdown summary was missing.".to_string(),
                ))
            })?;
        let bytes = md_text.as_bytes();
        std::fs::write(&tmp_path, bytes).map_err(|e| {
            let _ = std::fs::remove_file(&tmp_path);
            CommandErrorPayload::from(KakapoVgError::InvalidPath(format!(
                "Failed to write exported Markdown: {e}"
            )))
        })?;
        std::fs::rename(&tmp_path, &dest_path).map_err(|e| {
            let _ = std::fs::remove_file(&tmp_path);
            CommandErrorPayload::from(KakapoVgError::InvalidPath(format!(
                "Failed to finalize exported Markdown: {e}"
            )))
        })?;
        bytes.len() as u64
    };

    Ok(json!({
        "exported_path": dest_path.to_string_lossy().to_string(),
        "format": fmt,
        "size_bytes": size_bytes,
    }))
}

#[tauri::command]
pub async fn start_batch_scan(
    state: State<'_, AppState>,
    args: BatchScanArgs,
) -> Result<Value, CommandErrorPayload> {
    if args.video_ids.is_empty() || args.video_ids.len() > 50 {
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            "Batch scan requires between 1 and 50 video IDs.".to_string(),
        )));
    }
    for vid in &args.video_ids {
        validate_identifier(vid, "video")?;
    }
    let mut body = serde_json::Map::new();
    body.insert("video_ids".to_string(), json!(args.video_ids));
    if let Some(mode) = args.extraction_mode {
        body.insert("extraction_mode".to_string(), json!(mode));
    }
    if let Some(profile) = args
        .profile
        .filter(|v| v == "eco" || v == "balanced" || v == "performance")
    {
        body.insert("profile".to_string(), json!(profile));
    }
    if let Some(cid) = args.collection_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&cid, "collection")?;
        body.insert("collection_id".to_string(), json!(cid));
    }
    if let Some(m) = args.enable_mirror {
        body.insert("enable_mirror".to_string(), json!(m));
    }
    if let Some(c) = args.enable_crop {
        body.insert("enable_crop".to_string(), json!(c));
    }
    if let Some(t) = args.enable_border_trim {
        body.insert("enable_border_trim".to_string(), json!(t));
    }
    if let Some(a) = args.include_audio {
        body.insert("include_audio".to_string(), json!(a));
    }
    if let Some(r) = args.generate_report {
        body.insert("generate_report".to_string(), json!(r));
    }
    if let Some(p) = args.include_pdf {
        body.insert("include_pdf".to_string(), json!(p));
    }
    forward_to_engine(
        &state,
        Method::POST,
        "/v1/scans/batch",
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

// ---------------------------------------------------------------------------
// M9: OS Keychain Credentials, Online Source Discovery & Safe Native Opener
// ---------------------------------------------------------------------------

#[tauri::command]
pub async fn get_discovery_credentials_status(
    state: State<'_, AppState>,
) -> Result<DiscoveryCredentialsStatus, CommandErrorPayload> {
    state
        .credentials
        .status()
        .map_err(CommandErrorPayload::from)
}

#[tauri::command]
pub async fn set_discovery_credential(
    state: State<'_, AppState>,
    args: SetCredentialArgs,
) -> Result<DiscoveryCredentialsStatus, CommandErrorPayload> {
    let provider = CredentialProvider::from_str_strict(&args.provider)
        .map_err(CommandErrorPayload::from)?;
    state
        .credentials
        .set(provider, &args.api_key)
        .map_err(CommandErrorPayload::from)?;
    state
        .credentials
        .status()
        .map_err(CommandErrorPayload::from)
}

#[tauri::command]
pub async fn delete_discovery_credential(
    state: State<'_, AppState>,
    provider: String,
) -> Result<DiscoveryCredentialsStatus, CommandErrorPayload> {
    let parsed =
        CredentialProvider::from_str_strict(&provider).map_err(CommandErrorPayload::from)?;
    state
        .credentials
        .delete(parsed)
        .map_err(CommandErrorPayload::from)?;
    state
        .credentials
        .status()
        .map_err(CommandErrorPayload::from)
}

#[tauri::command]
pub async fn list_source_candidates(
    state: State<'_, AppState>,
    video_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&video_id, "video")?;
    forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/videos/{video_id}/source-candidates"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn save_source_candidate(
    state: State<'_, AppState>,
    args: SaveSourceCandidateArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let safe_url =
        validate_external_https_url(&args.source_url).map_err(CommandErrorPayload::from)?;
    let mut body = serde_json::Map::new();
    if let Some(job_id) = args.scan_job_id.filter(|v| !v.trim().is_empty()) {
        validate_identifier(&job_id, "scan job")?;
        body.insert("scan_job_id".to_string(), json!(job_id));
    }
    body.insert("provider".to_string(), json!(args.provider));
    body.insert("source_url".to_string(), json!(safe_url));
    if let Some(title) = args.title {
        body.insert("title".to_string(), json!(title));
    }
    if let Some(author) = args.channel_or_author {
        body.insert("channel_or_author".to_string(), json!(author));
    }
    if let Some(pub_at) = args.published_at {
        body.insert("published_at".to_string(), json!(pub_at));
    }
    if let Some(notes) = args.evidence_notes {
        body.insert("evidence_notes".to_string(), json!(notes));
    }
    forward_to_engine(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/source-candidates", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(15),
    )
    .await
}

#[tauri::command]
pub async fn inspect_reference_url(
    state: State<'_, AppState>,
    args: InspectReferenceUrlArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let safe_url = validate_external_https_url(&args.url).map_err(CommandErrorPayload::from)?;
    let fetch_meta = args.fetch_metadata.unwrap_or(true);

    let mut body = serde_json::Map::new();
    body.insert("url".to_string(), json!(safe_url));
    body.insert("fetch_metadata".to_string(), json!(fetch_meta));
    if let Some(title) = args.title {
        body.insert("title".to_string(), json!(title));
    }
    if let Some(author) = args.channel_or_author {
        body.insert("channel_or_author".to_string(), json!(author));
    }
    if let Some(notes) = args.evidence_notes {
        body.insert("evidence_notes".to_string(), json!(notes));
    }

    // Optional 1-unit YouTube videos.list publishedAt enrichment if a YouTube key is stored
    let optional_yt_key = if fetch_meta {
        state
            .credentials
            .get(CredentialProvider::YouTubeDataApi)
            .ok()
            .flatten()
    } else {
        None
    };

    let mut headers: Vec<(&str, &str)> = Vec::new();
    if let Some(ref secret) = optional_yt_key {
        headers.push((YOUTUBE_KEY_HEADER, secret.expose()));
    }

    forward_to_engine_with_headers(
        &state,
        Method::POST,
        &format!("/v1/videos/{}/source-candidates/url", args.video_id),
        Some(Value::Object(body)),
        Duration::from_secs(20),
        &headers,
    )
    .await
}

#[tauri::command]
pub async fn update_source_candidate(
    state: State<'_, AppState>,
    args: UpdateSourceCandidateArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.candidate_id, "source candidate")?;
    let mut body = serde_json::Map::new();
    if let Some(status) = args.verification_status {
        if status != "unverified" && status != "user_confirmed" && status != "dismissed" {
            return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
                "Invalid verification status.".to_string(),
            )));
        }
        body.insert("verification_status".to_string(), json!(status));
    }
    if let Some(notes) = args.evidence_notes {
        body.insert("evidence_notes".to_string(), json!(notes));
    }
    forward_to_engine(
        &state,
        Method::PATCH,
        &format!("/v1/source-candidates/{}", args.candidate_id),
        Some(Value::Object(body)),
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn delete_source_candidate(
    state: State<'_, AppState>,
    candidate_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&candidate_id, "source candidate")?;
    forward_to_engine(
        &state,
        Method::DELETE,
        &format!("/v1/source-candidates/{candidate_id}"),
        None,
        Duration::from_secs(10),
    )
    .await
}

#[tauri::command]
pub async fn search_youtube_discovery(
    state: State<'_, AppState>,
    args: YouTubeSearchArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let secret = state
        .credentials
        .get(CredentialProvider::YouTubeDataApi)
        .map_err(CommandErrorPayload::from)?;

    let mut body = serde_json::Map::new();
    body.insert("video_id".to_string(), json!(args.video_id));
    body.insert("query".to_string(), json!(args.query));
    if let Some(max_res) = args.max_results {
        body.insert("max_results".to_string(), json!(max_res.clamp(1, 10)));
    }
    if let Some(before) = args.published_before.filter(|v| !v.trim().is_empty()) {
        body.insert("published_before".to_string(), json!(before));
    }
    if let Some(after) = args.published_after.filter(|v| !v.trim().is_empty()) {
        body.insert("published_after".to_string(), json!(after));
    }

    let mut headers: Vec<(&str, &str)> = Vec::new();
    if let Some(ref key) = secret {
        headers.push((YOUTUBE_KEY_HEADER, key.expose()));
    }

    forward_to_engine_with_headers(
        &state,
        Method::POST,
        "/v1/discovery/youtube/search",
        Some(Value::Object(body)),
        Duration::from_secs(20),
        &headers,
    )
    .await
}

#[tauri::command]
pub async fn lookup_acoustid_discovery(
    state: State<'_, AppState>,
    args: AcoustIdLookupArgs,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&args.video_id, "video")?;
    let secret = state
        .credentials
        .get(CredentialProvider::AcoustId)
        .map_err(CommandErrorPayload::from)?;

    let mut body = serde_json::Map::new();
    body.insert("video_id".to_string(), json!(args.video_id));
    if let Some(min_score) = args.min_score {
        body.insert("min_score".to_string(), json!(min_score.clamp(0.0, 1.0)));
    }

    let mut headers: Vec<(&str, &str)> = Vec::new();
    if let Some(ref key) = secret {
        headers.push((ACOUSTID_KEY_HEADER, key.expose()));
    }

    forward_to_engine_with_headers(
        &state,
        Method::POST,
        "/v1/discovery/acoustid/lookup",
        Some(Value::Object(body)),
        Duration::from_secs(60),
        &headers,
    )
    .await
}

#[tauri::command]
pub async fn open_external_url(url: String) -> Result<Value, CommandErrorPayload> {
    let safe_url = validate_external_https_url(&url).map_err(CommandErrorPayload::from)?;
    tauri_plugin_opener::open_url(&safe_url, None::<&str>).map_err(|err| {
        CommandErrorPayload::from(KakapoVgError::InvalidUrl(format!(
            "Unable to open external browser: {err}"
        )))
    })?;
    Ok(json!({ "opened": true, "url": safe_url }))
}

#[tauri::command]
pub async fn reveal_frame_in_folder(
    state: State<'_, AppState>,
    frame_id: String,
) -> Result<Value, CommandErrorPayload> {
    validate_identifier(&frame_id, "frame")?;
    let env = forward_to_engine(
        &state,
        Method::GET,
        &format!("/v1/media/resolve?kind=frame&id={frame_id}"),
        None,
        Duration::from_secs(10),
    )
    .await?;

    let ok = env.get("ok").and_then(Value::as_bool).unwrap_or(false);
    if !ok {
        let msg = env
            .pointer("/error/message")
            .and_then(Value::as_str)
            .unwrap_or("Extracted keyframe could not be resolved.");
        return Err(CommandErrorPayload::from(KakapoVgError::InvalidPath(
            msg.to_string(),
        )));
    }

    let file_path_str = env
        .pointer("/data/file_path")
        .and_then(Value::as_str)
        .ok_or_else(|| {
            CommandErrorPayload::from(KakapoVgError::InvalidPath(
                "Engine did not return a local keyframe path.".to_string(),
            ))
        })?;

    let canonical =
        validate_local_frame_reveal_path(file_path_str).map_err(CommandErrorPayload::from)?;

    tauri_plugin_opener::reveal_item_in_dir(&canonical).map_err(|err| {
        CommandErrorPayload::from(KakapoVgError::InvalidPath(format!(
            "Unable to reveal keyframe in folder: {err}"
        )))
    })?;

    Ok(json!({
        "revealed": true,
        "frame_id": frame_id,
    }))
}

const MAX_NOTICES_BYTES: usize = 512 * 1024;

pub fn load_release_notices(resource_dir: Option<&Path>) -> Value {
    let mut candidates: Vec<(PathBuf, &'static str)> = Vec::new();
    if let Some(res) = resource_dir {
        candidates.push((
            res.join("licenses").join("THIRD_PARTY_NOTICES.txt"),
            "bundled",
        ));
    }
    if let Ok(cwd) = std::env::current_dir() {
        for dir in [Some(cwd.as_path()), cwd.parent()].into_iter().flatten() {
            candidates.push((
                dir.join("src-tauri")
                    .join("resources")
                    .join("licenses")
                    .join("THIRD_PARTY_NOTICES.txt"),
                "workspace_staged",
            ));
            candidates.push((dir.join("THIRD_PARTY_LICENSES.md"), "workspace_doc"));
        }
    }

    let sbom_available = resource_dir
        .map(|res| res.join("licenses").join("SBOM-cyclonedx.json").is_file())
        .unwrap_or(false);

    for (path, source) in candidates {
        if path.is_file() {
            if let Ok(bytes) = std::fs::read(&path) {
                let slice = if bytes.len() > MAX_NOTICES_BYTES {
                    &bytes[..MAX_NOTICES_BYTES]
                } else {
                    &bytes[..]
                };
                let text = String::from_utf8_lossy(slice).to_string();
                return json!({
                    "app_version": env!("CARGO_PKG_VERSION"),
                    "license": "Apache-2.0",
                    "notices_text": text,
                    "notices_source": source,
                    "sbom_available": sbom_available,
                });
            }
        }
    }

    json!({
        "app_version": env!("CARGO_PKG_VERSION"),
        "license": "Apache-2.0",
        "notices_text": "Kakapo VG — Apache License 2.0.\nIncludes open-source components under MIT, Apache-2.0, BSD-3-Clause, and LGPLv2.1+ (FFmpeg, FFprobe, Chromaprint invoked strictly as external subprocesses). See THIRD_PARTY_LICENSES.md in the source repository for complete notices and LGPL source links.",
        "notices_source": "fallback",
        "sbom_available": sbom_available,
    })
}

#[tauri::command]
pub async fn get_release_notices(state: State<'_, AppState>) -> Result<Value, CommandErrorPayload> {
    Ok(load_release_notices(state.resource_dir.as_deref()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loads_bundled_release_notices_and_sbom_flag() {
        let base = std::env::temp_dir().join(format!(
            "kakapo-vg-notices-test-{}",
            uuid::Uuid::new_v4()
        ));
        let lic_dir = base.join("licenses");
        std::fs::create_dir_all(&lic_dir).expect("create licenses dir");
        std::fs::write(
            lic_dir.join("THIRD_PARTY_NOTICES.txt"),
            "Kakapo VG v1.0.0 Notices — LGPLv2.1+ FFmpeg & Chromaprint",
        )
        .expect("write notices");
        std::fs::write(lic_dir.join("SBOM-cyclonedx.json"), "{}").expect("write sbom");

        let payload = load_release_notices(Some(&base));
        assert_eq!(
            payload.get("app_version").and_then(Value::as_str),
            Some("1.0.0")
        );
        assert_eq!(
            payload.get("notices_source").and_then(Value::as_str),
            Some("bundled")
        );
        assert_eq!(
            payload.get("sbom_available").and_then(Value::as_bool),
            Some(true)
        );
        assert!(payload
            .get("notices_text")
            .and_then(Value::as_str)
            .unwrap_or("")
            .contains("LGPLv2.1+"));

        let _ = std::fs::remove_dir_all(&base);
    }
}
