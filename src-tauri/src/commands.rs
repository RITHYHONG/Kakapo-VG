use std::time::Duration;

use reqwest::Method;
use serde::Deserialize;
use serde_json::{json, Value};
use tauri::State;

use crate::error::{CommandErrorPayload, KakapoVgError};
use crate::ipc::EngineClient;
use crate::security::validate_local_video_path;
use crate::sidecar::{SidecarManager, SidecarStatus};

pub struct AppState {
    pub sidecar: SidecarManager,
    pub client: EngineClient,
}

#[derive(Debug, Deserialize)]
pub struct ImportVideoArgs {
    pub source_path: String,
    pub role: String,
    pub display_name: Option<String>,
    pub notes: Option<String>,
    pub profile: Option<String>,
}

async fn forward_to_engine(
    state: &State<'_, AppState>,
    method: Method,
    path: &str,
    body: Option<Value>,
    timeout: Duration,
) -> Result<Value, CommandErrorPayload> {
    let (port, token) = state
        .sidecar
        .ensure_running()
        .await
        .map_err(CommandErrorPayload::from)?;

    state
        .client
        .request_json(port, &token, method, path, body, timeout)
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
    search: Option<String>,
) -> Result<Value, CommandErrorPayload> {
    let mut query_parts: Vec<String> = Vec::new();
    if let Some(r) = role.filter(|v| v == "query" || v == "reference") {
        query_parts.push(format!("role={r}"));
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
