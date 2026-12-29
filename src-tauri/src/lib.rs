pub mod commands;
pub mod credentials;
pub mod error;
pub mod ipc;
pub mod media_protocol;
pub mod security;
pub mod sidecar;

use std::sync::Arc;

use tauri::{Manager, RunEvent};
use tracing::warn;

use crate::commands::AppState;
use crate::credentials::OsKeyringStore;
use crate::ipc::EngineClient;
use crate::sidecar::{resolve_workspace_engine_dir, SidecarManager};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "kakapo_vg_lib=info".into()),
        )
        .init();

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .register_asynchronous_uri_scheme_protocol(
            media_protocol::MEDIA_SCHEME,
            |ctx, request, responder| {
                media_protocol::handle_media_request(ctx.app_handle().clone(), request, responder);
            },
        )
        .setup(|app| {
            let data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| std::env::temp_dir().join("kakapo-vg-data"));
            let engine_dir = resolve_workspace_engine_dir();
            let resource_dir = app.path().resource_dir().ok();

            let sidecar = SidecarManager::new(data_dir, engine_dir, resource_dir.clone());
            let client = EngineClient::new().expect("Failed to initialize loopback HTTP client");

            let startup_sidecar = sidecar.clone();
            tauri::async_runtime::spawn(async move {
                if let Err(err) = startup_sidecar.ensure_running().await {
                    warn!("Deferred sidecar startup warning: {err}");
                }
            });

            app.manage(AppState {
                sidecar,
                client,
                credentials: Arc::new(OsKeyringStore),
                resource_dir,
            });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_sidecar_status,
            commands::restart_sidecar,
            commands::get_health,
            commands::get_diagnostics,
            commands::get_dashboard_stats,
            commands::import_video,
            commands::list_videos,
            commands::get_video,
            commands::delete_video,
            commands::list_jobs,
            commands::get_job,
            commands::cancel_job,
            commands::retry_job,
            commands::get_settings,
            commands::update_settings,
            commands::backup_database,
            commands::extract_video_frames,
            commands::detect_video_scenes,
            commands::list_video_scenes,
            commands::list_video_frames,
            commands::generate_preview_proxy,
            commands::get_storage_summary,
            commands::cleanup_storage,
            commands::list_models,
            commands::download_model,
            commands::cancel_model_download,
            commands::import_model_file,
            commands::activate_model,
            commands::delete_model,
            commands::embed_video_frames,
            commands::compare_videos,
            commands::list_collections,
            commands::create_collection,
            commands::update_collection,
            commands::delete_collection,
            commands::add_video_to_collection,
            commands::remove_video_from_collection,
            commands::get_index_status,
            commands::verify_index,
            commands::backup_index,
            commands::rebuild_index,
            commands::index_reference_video,
            commands::search_reference_library,
            commands::import_audio_reference,
            commands::list_audio_assets,
            commands::delete_audio_asset,
            commands::add_audio_to_collection,
            commands::remove_audio_from_collection,
            commands::analyze_video_audio,
            commands::search_video_audio,
            commands::start_segment_matching,
            commands::list_video_matches,
            commands::clear_video_matches,
            commands::update_match_review_notes,
            commands::generate_video_report,
            commands::list_reports,
            commands::get_report,
            commands::delete_report,
            commands::export_report_file,
            commands::start_batch_scan,
            commands::get_discovery_credentials_status,
            commands::set_discovery_credential,
            commands::delete_discovery_credential,
            commands::list_source_candidates,
            commands::save_source_candidate,
            commands::inspect_reference_url,
            commands::update_source_candidate,
            commands::delete_source_candidate,
            commands::search_youtube_discovery,
            commands::lookup_acoustid_discovery,
            commands::open_external_url,
            commands::reveal_frame_in_folder,
            commands::get_release_notices,
        ])
        .build(tauri::generate_context!())
        .expect("Failed to build Kakapo VG desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = app_handle.try_state::<AppState>() {
                let sidecar = state.sidecar.clone();
                let client = state.client.clone();
                tauri::async_runtime::block_on(async move {
                    sidecar.shutdown(&client).await;
                });
            }
        }
    });
}
