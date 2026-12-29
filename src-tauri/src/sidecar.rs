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

#[cfg(windows)]
mod windows_job {
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    /// RAII wrapper around a Windows Job Object configured with KILL_ON_JOB_CLOSE
    /// so unexpected desktop host termination never leaves an orphaned Python sidecar.
    #[derive(Debug)]
    pub struct WindowsJobGuard {
        handle: HANDLE,
    }

    // Safety: Job object HANDLEs are kernel objects safe to move across threads.
    unsafe impl Send for WindowsJobGuard {}

    impl WindowsJobGuard {
        pub fn create() -> Option<Self> {
            let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
            if handle.is_null() {
                return None;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { std::mem::zeroed() };
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = unsafe {
                SetInformationJobObject(
                    handle,
                    JobObjectExtendedLimitInformation,
                    (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                )
            };
            if ok == 0 {
                unsafe {
                    CloseHandle(handle);
                }
                return None;
            }
            Some(Self { handle })
        }

        pub fn assign_child(&self, child: &Child) -> bool {
            let proc_handle = child.as_raw_handle() as HANDLE;
            let ok = unsafe { AssignProcessToJobObject(self.handle, proc_handle) };
            ok != 0
        }
    }

    impl Drop for WindowsJobGuard {
        fn drop(&mut self) {
            if !self.handle.is_null() {
                unsafe {
                    CloseHandle(self.handle);
                }
                self.handle = std::ptr::null_mut();
            }
        }
    }
}

#[derive(Debug)]
struct RunningSidecar {
    child: Child,
    #[cfg(windows)]
    _job_guard: Option<windows_job::WindowsJobGuard>,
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
    resource_dir: Option<PathBuf>,
    inner: Arc<Mutex<SidecarInner>>,
}

impl SidecarManager {
    pub fn new(
        data_dir: PathBuf,
        workspace_engine_dir: PathBuf,
        resource_dir: Option<PathBuf>,
    ) -> Self {
        Self {
            data_dir,
            workspace_engine_dir,
            resource_dir,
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

    fn resolve_sidecar_command(&self) -> (PathBuf, Vec<String>, bool) {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        resolve_sidecar_command_from(
            self.resource_dir.as_deref(),
            exe_dir.as_deref(),
            &self.workspace_engine_dir,
        )
    }

    fn resolve_bundled_tools(&self) -> (Option<PathBuf>, Option<PathBuf>, Option<PathBuf>) {
        let exe_dir = std::env::current_exe()
            .ok()
            .and_then(|p| p.parent().map(Path::to_path_buf));
        let ffmpeg = resolve_tool_binary_from(
            "ffmpeg",
            "KAKAPO_VG_FFMPEG_BIN",
            self.resource_dir.as_deref(),
            exe_dir.as_deref(),
        );
        let ffprobe = resolve_tool_binary_from(
            "ffprobe",
            "KAKAPO_VG_FFPROBE_BIN",
            self.resource_dir.as_deref(),
            exe_dir.as_deref(),
        );
        let fpcalc = resolve_tool_binary_from(
            "fpcalc",
            "KAKAPO_VG_FPCALC_BIN",
            self.resource_dir.as_deref(),
            exe_dir.as_deref(),
        );
        (ffmpeg, ffprobe, fpcalc)
    }

    fn spawn_locked(&self) -> Result<RunningSidecar, KakapoVgError> {
        let token = AuthToken::generate();
        let (program, args, is_bundled_sidecar) = self.resolve_sidecar_command();
        let (ffmpeg_bin, ffprobe_bin, fpcalc_bin) = self.resolve_bundled_tools();

        let mut cmd = Command::new(&program);
        cmd.args(&args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

        if is_bundled_sidecar {
            if let Some(parent) = program.parent() {
                cmd.current_dir(parent);
            }
        } else if self.workspace_engine_dir.is_dir() {
            cmd.current_dir(&self.workspace_engine_dir);
        }

        let mut child = cmd.spawn().map_err(|err| {
            KakapoVgError::SidecarUnavailable(format!(
                "Failed to spawn local engine ({}): {err}",
                program.display()
            ))
        })?;

        #[cfg(windows)]
        let job_guard = windows_job::WindowsJobGuard::create().and_then(|guard| {
            if guard.assign_child(&child) {
                Some(guard)
            } else {
                warn!("Unable to assign sidecar child process to Windows Job Object; falling back to parent watchdog.");
                None
            }
        });

        let mut bootstrap_map = serde_json::Map::new();
        bootstrap_map.insert("auth_token".into(), serde_json::json!(token.expose()));
        bootstrap_map.insert(
            "data_dir".into(),
            serde_json::json!(self.data_dir.to_string_lossy()),
        );
        bootstrap_map.insert("parent_pid".into(), serde_json::json!(std::process::id()));
        bootstrap_map.insert("port".into(), serde_json::json!(0));
        if let Some(ref path) = ffmpeg_bin {
            bootstrap_map.insert(
                "ffmpeg_bin".into(),
                serde_json::json!(path.to_string_lossy()),
            );
        }
        if let Some(ref path) = ffprobe_bin {
            bootstrap_map.insert(
                "ffprobe_bin".into(),
                serde_json::json!(path.to_string_lossy()),
            );
        }
        if let Some(ref path) = fpcalc_bin {
            bootstrap_map.insert(
                "fpcalc_bin".into(),
                serde_json::json!(path.to_string_lossy()),
            );
        }
        let bootstrap = serde_json::Value::Object(bootstrap_map);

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
            #[cfg(windows)]
            _job_guard: job_guard,
            port: handshake.port,
            pid: handshake.pid,
            token,
            version: handshake.version,
            schema_revision: handshake.schema_revision,
            recovered_jobs: handshake.recovered_jobs,
        })
    }
}

fn bundled_executable_name(base: &str) -> String {
    if cfg!(windows) {
        format!("{base}.exe")
    } else {
        base.to_string()
    }
}

pub fn resolve_sidecar_command_from(
    resource_dir: Option<&Path>,
    exe_dir: Option<&Path>,
    workspace_engine_dir: &Path,
) -> (PathBuf, Vec<String>, bool) {
    let bundled_name = bundled_executable_name("kakapo-vg-engine");

    // 1. Packaged Tauri 2 resource directory (--onedir PyInstaller layout)
    if let Some(res) = resource_dir {
        let onedir = res
            .join("sidecar")
            .join("kakapo-vg-engine")
            .join(&bundled_name);
        if onedir.is_file() {
            return (onedir, vec![], true);
        }
        let flat = res.join("sidecar").join(&bundled_name);
        if flat.is_file() {
            return (flat, vec![], true);
        }
    }

    // 2. Portable layout alongside the desktop executable
    if let Some(dir) = exe_dir {
        let onedir = dir
            .join("sidecar")
            .join("kakapo-vg-engine")
            .join(&bundled_name);
        if onedir.is_file() {
            return (onedir, vec![], true);
        }
        let direct = dir.join(&bundled_name);
        if direct.is_file() {
            return (direct, vec![], true);
        }
    }

    // 3. Development: prefer workspace engine/.venv Python 3.12
    let venv_python = if cfg!(windows) {
        workspace_engine_dir
            .join(".venv")
            .join("Scripts")
            .join("python.exe")
    } else {
        workspace_engine_dir.join(".venv").join("bin").join("python")
    };
    if venv_python.is_file() {
        return (
            venv_python,
            vec!["-m".into(), "kakapo_vg_engine".into()],
            false,
        );
    }

    let fallback = if cfg!(windows) {
        PathBuf::from("python")
    } else {
        PathBuf::from("python3.12")
    };
    (fallback, vec!["-m".into(), "kakapo_vg_engine".into()], false)
}

pub fn resolve_tool_binary_from(
    tool_name: &str,
    env_var: &str,
    resource_dir: Option<&Path>,
    exe_dir: Option<&Path>,
) -> Option<PathBuf> {
    if let Ok(raw) = std::env::var(env_var) {
        let trimmed = raw.trim();
        if !trimmed.is_empty() {
            let candidate = PathBuf::from(trimmed);
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }

    let bin_name = bundled_executable_name(tool_name);
    if let Some(res) = resource_dir {
        let candidate = res.join("bin").join(&bin_name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    if let Some(dir) = exe_dir {
        let candidate = dir.join("bin").join(&bin_name);
        if candidate.is_file() {
            return Some(candidate);
        }
    }
    None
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
            let manager = SidecarManager::new(unique_dir.clone(), engine_dir, None);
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

    #[test]
    fn resolves_bundled_onedir_sidecar_before_workspace_venv() {
        let base = std::env::temp_dir().join(format!(
            "kakapo-vg-resolve-sidecar-{}",
            uuid::Uuid::new_v4()
        ));
        let res_dir = base.join("resources");
        let onedir = res_dir.join("sidecar").join("kakapo-vg-engine");
        let fake_engine = base.join("engine");
        let fake_venv = if cfg!(windows) {
            fake_engine.join(".venv").join("Scripts")
        } else {
            fake_engine.join(".venv").join("bin")
        };

        std::fs::create_dir_all(&onedir).expect("create onedir");
        std::fs::create_dir_all(&fake_venv).expect("create venv");

        let bundled_exe = onedir.join(bundled_executable_name("kakapo-vg-engine"));
        std::fs::write(&bundled_exe, b"stub").expect("write bundled exe");
        let venv_exe = fake_venv.join(if cfg!(windows) { "python.exe" } else { "python" });
        std::fs::write(&venv_exe, b"stub").expect("write venv exe");

        let (cmd, args, is_bundled) =
            resolve_sidecar_command_from(Some(&res_dir), None, &fake_engine);
        assert!(is_bundled);
        assert_eq!(cmd, bundled_exe);
        assert!(args.is_empty());

        let _ = std::fs::remove_dir_all(&base);
    }

    #[test]
    fn resolves_bundled_lgpl_tools_from_resource_dir() {
        let base = std::env::temp_dir().join(format!(
            "kakapo-vg-resolve-tools-{}",
            uuid::Uuid::new_v4()
        ));
        let bin_dir = base.join("bin");
        std::fs::create_dir_all(&bin_dir).expect("create bin dir");

        let ffmpeg = bin_dir.join(bundled_executable_name("ffmpeg"));
        let fpcalc = bin_dir.join(bundled_executable_name("fpcalc"));
        std::fs::write(&ffmpeg, b"stub").expect("write ffmpeg");
        std::fs::write(&fpcalc, b"stub").expect("write fpcalc");

        let found_ffmpeg = resolve_tool_binary_from(
            "ffmpeg",
            "KAKAPO_VG_NONEXISTENT_TEST_FFMPEG_OVERRIDE",
            Some(&base),
            None,
        );
        let found_fpcalc = resolve_tool_binary_from(
            "fpcalc",
            "KAKAPO_VG_NONEXISTENT_TEST_FPCALC_OVERRIDE",
            Some(&base),
            None,
        );
        assert_eq!(found_ffmpeg.as_deref(), Some(ffmpeg.as_path()));
        assert_eq!(found_fpcalc.as_deref(), Some(fpcalc.as_path()));

        let _ = std::fs::remove_dir_all(&base);
    }

    #[cfg(windows)]
    #[test]
    fn windows_job_object_initializes_cleanly() {
        let guard = windows_job::WindowsJobGuard::create();
        assert!(guard.is_some());
    }
}
