use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tokio::sync::Mutex;
use tracing::{info, warn};

use crate::error::KakapoVgError;
use crate::ipc::EngineClient;
use crate::security::AuthToken;

#[derive(Debug, Clone, Serialize)]
pub struct SidecarStatus {
    pub running: bool,
    pub host: String,
    pub port: Option<u16>,
    pub pid: Option<u32>,
    pub version: Option<String>,
    pub schema_revision: Option<String>,
    pub recovered_jobs: u64,
    pub restart_count: u32,
    pub last_error: Option<String>,
}

#[derive(Debug, Deserialize)]
struct ReadyHandshake {
    event: String,
    host: String,
    port: u16,
    pid: u32,
    version: String,
    schema_revision: String,
    #[serde(default)]
    recovered_jobs: u64,
}

#[derive(Debug)]
struct RunningSidecar {
    child: Child,
    port: u16,
    pid: u32,
    token: AuthToken,
    version: String,
    schema_revision: String,
    recovered_jobs: u64,
}

#[derive(Debug)]
struct SidecarInner {
    running: Option<RunningSidecar>,
    restart_count: u32,
    last_error: Option<String>,
}

#[derive(Clone)]
pub struct SidecarManager {
    data_dir: PathBuf,
    workspace_engine_dir: PathBuf,
    inner: Arc<Mutex<SidecarInner>>,
}

impl SidecarManager {
    pub fn new(data_dir: PathBuf, workspace_engine_dir: PathBuf) -> Self {
        Self {
            data_dir,
            workspace_engine_dir,
            inner: Arc::new(Mutex::new(SidecarInner {
                running: None,
                restart_count: 0,
                last_error: None,
            })),
        }
    }

    pub async fn ensure_running(&self) -> Result<(u16, AuthToken), KakapoVgError> {
        let mut guard = self.inner.lock().await;
        if let Some(ref mut proc_state) = guard.running {
            match proc_state.child.try_wait() {
                Ok(None) => return Ok((proc_state.port, proc_state.token.clone())),
                Ok(Some(status)) => {
                    warn!("Python sidecar exited unexpectedly with status: {status}");
                    guard.last_error = Some(format!("Sidecar exited unexpectedly ({status})"));
                    guard.running = None;
                    guard.restart_count += 1;
                }
                Err(err) => {
                    warn!("Failed checking sidecar exit status: {err}");
                    guard.running = None;
                    guard.restart_count += 1;
                }
            }
        }

        let launched = self.spawn_locked()?;
        let creds = (launched.port, launched.token.clone());
        guard.running = Some(launched);
        guard.last_error = None;
        Ok(creds)
    }

    pub async fn status(&self) -> SidecarStatus {
        let mut guard = self.inner.lock().await;
        if let Some(ref mut proc_state) = guard.running {
            if let Ok(Some(exit_status)) = proc_state.child.try_wait() {
                guard.last_error = Some(format!("Sidecar exited ({exit_status})"));
                guard.running = None;
            }
        }

        match guard.running {
            Some(ref state) => SidecarStatus {
                running: true,
                host: "127.0.0.1".to_string(),
                port: Some(state.port),
                pid: Some(state.pid),
                version: Some(state.version.clone()),
                schema_revision: Some(state.schema_revision.clone()),
                recovered_jobs: state.recovered_jobs,
                restart_count: guard.restart_count,
                last_error: guard.last_error.clone(),
            },
            None => SidecarStatus {
                running: false,
                host: "127.0.0.1".to_string(),
                port: None,
                pid: None,
                version: None,
                schema_revision: None,
                recovered_jobs: 0,
                restart_count: guard.restart_count,
                last_error: guard.last_error.clone(),
            },
        }
    }

    pub async fn restart(&self, client: &EngineClient) -> Result<SidecarStatus, KakapoVgError> {
        self.shutdown(client).await;
        {
            let mut guard = self.inner.lock().await;
            guard.restart_count += 1;
        }
        let _ = self.ensure_running().await?;
        Ok(self.status().await)
    }

    pub async fn shutdown(&self, client: &EngineClient) {
        let taken = {
            let mut guard = self.inner.lock().await;
            guard.running.take()
        };

        if let Some(mut state) = taken {
            let _ = client
                .request_json(
                    state.port,
                    &state.token,
                    reqwest::Method::POST,
                    "/v1/system/shutdown",
                    None,
                    Duration::from_secs(3),
                )
                .await;

            for _ in 0..30 {
                if let Ok(Some(_)) = state.child.try_wait() {
                    info!("Kakapo VG Python sidecar shut down cleanly.");
                    return;
                }
                tokio::time::sleep(Duration::from_millis(100)).await;
            }

            warn!("Sidecar did not exit within grace period; terminating forcefully.");
            let _ = state.child.kill();
            let _ = state.child.wait();
        }
    }

    fn resolve_sidecar_command(&self) -> (PathBuf, Vec<String>) {
        // Production: prefer a PyInstaller sidecar bundled alongside the executable
        if let Ok(exe_path) = std::env::current_exe() {
            if let Some(exe_dir) = exe_path.parent() {
                let bundled_name = if cfg!(windows) {
                    "kakapo-vg-engine.exe"
                } else {
                    "kakapo-vg-engine"
                };
                let candidate = exe_dir.join(bundled_name);
                if candidate.is_file() {
                    return (candidate, vec![]);
                }
            }
        }

        // Development: prefer workspace engine/.venv Python 3.12
        let venv_python = if cfg!(windows) {
            self.workspace_engine_dir
                .join(".venv")
                .join("Scripts")
                .join("python.exe")
        } else {
            self.workspace_engine_dir
                .join(".venv")
                .join("bin")
                .join("python")
        };

        if venv_python.is_file() {
            return (venv_python, vec!["-m".into(), "kakapo_vg_engine".into()]);
        }

        let fallback = if cfg!(windows) {
            PathBuf::from("python")
        } else {
            PathBuf::from("python3.12")
        };
        (fallback, vec!["-m".into(), "kakapo_vg_engine".into()])
    }

    fn spawn_locked(&self) -> Result<RunningSidecar, KakapoVgError> {
        let token = AuthToken::generate();
        let (program, args) = self.resolve_sidecar_command();

        let mut cmd = Command::new(&program);
        cmd.args(&args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

        if self.workspace_engine_dir.is_dir() {
            cmd.current_dir(&self.workspace_engine_dir);
        }

        let mut child = cmd.spawn().map_err(|err| {
            KakapoVgError::SidecarUnavailable(format!(
                "Failed to spawn local engine ({}): {err}",
                program.display()
            ))
        })?;

        let bootstrap = serde_json::json!({
            "auth_token": token.expose(),
            "data_dir": self.data_dir.to_string_lossy(),
            "parent_pid": std::process::id(),
            "port": 0
        });

        if let Some(mut stdin) = child.stdin.take() {
            let serialized = serde_json::to_string(&bootstrap).map_err(|err| {
                KakapoVgError::SidecarUnavailable(format!("Bootstrap serialization failed: {err}"))
            })?;
            stdin.write_all(serialized.as_bytes()).map_err(|err| {
                KakapoVgError::SidecarUnavailable(format!("Failed writing bootstrap stdin: {err}"))
            })?;
            let _ = stdin.flush();
        }

        let stdout = child.stdout.take().ok_or_else(|| {
            KakapoVgError::SidecarUnavailable("Sidecar stdout pipe unavailable.".to_string())
        })?;

        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        reader.read_line(&mut line).map_err(|err| {
            let _ = child.kill();
            KakapoVgError::SidecarUnavailable(format!("Failed reading readiness line: {err}"))
        })?;

        let handshake: ReadyHandshake = serde_json::from_str(line.trim()).map_err(|err| {
            let _ = child.kill();
            KakapoVgError::SidecarUnavailable(format!(
                "Invalid sidecar readiness handshake: {err}"
            ))
        })?;

        if handshake.event != "ready" || handshake.host != "127.0.0.1" || handshake.port == 0 {
            let _ = child.kill();
            return Err(KakapoVgError::SidecarUnavailable(
                "Sidecar returned unexpected readiness payload.".to_string(),
            ));
        }

        info!(
            "Kakapo VG local engine ready on 127.0.0.1:{} (pid {}, schema {})",
            handshake.port, handshake.pid, handshake.schema_revision
        );

        // Keep draining stdout in a detached thread so unexpected library prints never trigger SIGPIPE.
        std::thread::spawn(move || {
            let mut sink = String::new();
            while let Ok(n) = reader.read_line(&mut sink) {
                if n == 0 {
                    break;
                }
                sink.clear();
            }
        });

        Ok(RunningSidecar {
            child,
            port: handshake.port,
            pid: handshake.pid,
            token,
            version: handshake.version,
            schema_revision: handshake.schema_revision,
            recovered_jobs: handshake.recovered_jobs,
        })
    }
}

pub fn resolve_workspace_engine_dir() -> PathBuf {
    if let Ok(explicit) = std::env::var("KAKAPO_VG_ENGINE_DIR") {
        let p = PathBuf::from(explicit);
        if p.is_dir() {
            return p;
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        let direct = cwd.join("engine");
        if direct.is_dir() {
            return direct;
        }
        if let Some(parent) = cwd.parent() {
            let sibling = parent.join("engine");
            if sibling.is_dir() {
                return sibling;
            }
        }
    }
    Path::new("engine").to_path_buf()
}

#[cfg(test)]
mod tests {
    use super::*;
    use reqwest::Method;

    #[test]
    fn sidecar_spawns_authenticates_and_shuts_down_cleanly() {
        let rt = tokio::runtime::Runtime::new().expect("tokio runtime should initialize");
        rt.block_on(async {
            let engine_dir = resolve_workspace_engine_dir();
            if !engine_dir.join(".venv").is_dir() {
                // Skip gracefully only if engine/.venv has not been bootstrapped yet.
                return;
            }

            let unique_dir = std::env::temp_dir().join(format!(
                "kakapo-vg-rust-sidecar-test-{}",
                uuid::Uuid::new_v4()
            ));
            let manager = SidecarManager::new(unique_dir.clone(), engine_dir);
            let client = EngineClient::new().expect("loopback EngineClient should initialize");

            let (port, token) = manager
                .ensure_running()
                .await
                .expect("Python sidecar should start and emit ready handshake");
            assert!(port > 0);

            let status = manager.status().await;
            assert!(status.running);
            assert_eq!(status.port, Some(port));
            assert_eq!(status.host, "127.0.0.1");
            assert_eq!(
                status.schema_revision.as_deref(),
                Some("0002_collection_audio_assets")
            );

            let health = client
                .request_json(
                    port,
                    &token,
                    Method::GET,
                    "/v1/health",
                    None,
                    Duration::from_secs(10),
                )
                .await
                .expect("Authenticated /v1/health request should succeed");
            assert_eq!(health.get("ok").and_then(|v| v.as_bool()), Some(true));
            assert_eq!(
                health
                    .get("data")
                    .and_then(|d| d.get("offline_mode"))
                    .and_then(|v| v.as_bool()),
                Some(true)
            );

            manager.shutdown(&client).await;
            let stopped = manager.status().await;
            assert!(!stopped.running);

            let _ = std::fs::remove_dir_all(&unique_dir);
        });
    }
}
