use std::fmt;
use std::net::{Ipv4Addr, Ipv6Addr};
use std::path::{Path, PathBuf};

use rand::rngs::OsRng;
use rand::RngCore;
use url::{Host, Url};

use crate::error::KakapoVgError;

/// Ephemeral 256-bit local IPC authentication token with redacted Debug formatting.
#[derive(Clone)]
pub struct AuthToken(String);

impl AuthToken {
    pub fn generate() -> Self {
        let mut bytes = [0u8; 32];
        OsRng.fill_bytes(&mut bytes);
        Self(hex::encode(bytes))
    }

    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for AuthToken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("AuthToken([REDACTED])")
    }
}

/// Validate and canonicalize a local video file path before handing it to the sidecar.
pub fn validate_local_video_path(raw: &str) -> Result<PathBuf, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(KakapoVgError::InvalidPath(
            "Video path cannot be empty.".to_string(),
        ));
    }
    if trimmed.contains('\0') || trimmed.chars().any(|c| (c as u32) < 32) {
        return Err(KakapoVgError::InvalidPath(
            "Video path contains disallowed control characters.".to_string(),
        ));
    }

    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err(KakapoVgError::InvalidPath(
            "Video path must be an absolute local path.".to_string(),
        ));
    }

    let canonical = std::fs::canonicalize(path)
        .map_err(|_| KakapoVgError::InvalidPath("Selected video file does not exist.".to_string()))?;

    let metadata = std::fs::metadata(&canonical)
        .map_err(|_| KakapoVgError::InvalidPath("Unable to read selected file metadata.".to_string()))?;

    if !metadata.is_file() {
        return Err(KakapoVgError::InvalidPath(
            "Selected path must point to a regular file.".to_string(),
        ));
    }
    if metadata.len() == 0 {
        return Err(KakapoVgError::InvalidPath(
            "Selected file is empty (0 bytes).".to_string(),
        ));
    }

    Ok(canonical)
}

/// Validate and canonicalize a local standalone audio file path before handing it to the sidecar.
pub fn validate_local_audio_path(raw: &str) -> Result<PathBuf, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(KakapoVgError::InvalidPath(
            "Audio path cannot be empty.".to_string(),
        ));
    }
    if trimmed.contains('\0') || trimmed.chars().any(|c| (c as u32) < 32) {
        return Err(KakapoVgError::InvalidPath(
            "Audio path contains disallowed control characters.".to_string(),
        ));
    }

    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err(KakapoVgError::InvalidPath(
            "Audio path must be an absolute local path.".to_string(),
        ));
    }

    let canonical = std::fs::canonicalize(path).map_err(|_| {
        KakapoVgError::InvalidPath("Selected audio file does not exist.".to_string())
    })?;

    let metadata = std::fs::metadata(&canonical).map_err(|_| {
        KakapoVgError::InvalidPath("Unable to read selected audio file metadata.".to_string())
    })?;

    if !metadata.is_file() {
        return Err(KakapoVgError::InvalidPath(
            "Selected audio path must point to a regular file.".to_string(),
        ));
    }
    if metadata.len() == 0 {
        return Err(KakapoVgError::InvalidPath(
            "Selected audio file is empty (0 bytes).".to_string(),
        ));
    }

    Ok(canonical)
}

const MAX_MODEL_FILE_BYTES: u64 = 2 * 1024 * 1024 * 1024;

/// Validate and canonicalize an air-gapped local `.onnx` vision model file path.
pub fn validate_local_model_path(raw: &str) -> Result<PathBuf, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(KakapoVgError::InvalidPath(
            "Model path cannot be empty.".to_string(),
        ));
    }
    if trimmed.contains('\0') || trimmed.chars().any(|c| (c as u32) < 32) {
        return Err(KakapoVgError::InvalidPath(
            "Model path contains disallowed control characters.".to_string(),
        ));
    }

    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err(KakapoVgError::InvalidPath(
            "Model path must be an absolute local path.".to_string(),
        ));
    }

    let has_onnx_ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("onnx"))
        .unwrap_or(false);
    if !has_onnx_ext {
        return Err(KakapoVgError::InvalidPath(
            "Only verified .onnx model files can be imported.".to_string(),
        ));
    }

    let canonical = std::fs::canonicalize(path)
        .map_err(|_| KakapoVgError::InvalidPath("Selected model file does not exist.".to_string()))?;

    let canonical_onnx = canonical
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case("onnx"))
        .unwrap_or(false);
    if !canonical_onnx {
        return Err(KakapoVgError::InvalidPath(
            "Resolved model file must use the .onnx extension.".to_string(),
        ));
    }

    let metadata = std::fs::metadata(&canonical)
        .map_err(|_| KakapoVgError::InvalidPath("Unable to read selected model file metadata.".to_string()))?;

    if !metadata.is_file() {
        return Err(KakapoVgError::InvalidPath(
            "Selected model path must point to a regular file.".to_string(),
        ));
    }
    if metadata.len() == 0 {
        return Err(KakapoVgError::InvalidPath(
            "Selected model file is empty (0 bytes).".to_string(),
        ));
    }
    if metadata.len() > MAX_MODEL_FILE_BYTES {
        return Err(KakapoVgError::InvalidPath(
            "Selected model file exceeds the 2 GiB safety limit.".to_string(),
        ));
    }

    Ok(canonical)
}

/// Validate a user-chosen local Save-As destination path for PDF or Markdown report export.
pub fn validate_local_export_path(raw: &str, expected_ext: &str) -> Result<PathBuf, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        return Err(KakapoVgError::InvalidPath(
            "Export destination path cannot be empty.".to_string(),
        ));
    }
    if trimmed.contains('\0') || trimmed.chars().any(|c| (c as u32) < 32) {
        return Err(KakapoVgError::InvalidPath(
            "Export destination path contains disallowed control characters.".to_string(),
        ));
    }

    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err(KakapoVgError::InvalidPath(
            "Export destination must be an absolute local file path.".to_string(),
        ));
    }

    let file_name = path.file_name().ok_or_else(|| {
        KakapoVgError::InvalidPath("Export destination must include a filename.".to_string())
    })?;

    let ext_matches = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.eq_ignore_ascii_case(expected_ext))
        .unwrap_or(false);
    if !ext_matches {
        return Err(KakapoVgError::InvalidPath(format!(
            "Export destination must end with .{expected_ext}."
        )));
    }

    let parent = path.parent().ok_or_else(|| {
        KakapoVgError::InvalidPath("Export destination has no parent directory.".to_string())
    })?;
    let canonical_parent = std::fs::canonicalize(parent).map_err(|_| {
        KakapoVgError::InvalidPath("Export parent directory does not exist.".to_string())
    })?;
    let parent_meta = std::fs::metadata(&canonical_parent).map_err(|_| {
        KakapoVgError::InvalidPath("Unable to inspect export parent directory.".to_string())
    })?;
    if !parent_meta.is_dir() {
        return Err(KakapoVgError::InvalidPath(
            "Export parent path is not a directory.".to_string(),
        ));
    }

    let final_path = canonical_parent.join(file_name);
    if let Ok(existing_meta) = std::fs::symlink_metadata(&final_path) {
        if existing_meta.file_type().is_symlink() || existing_meta.is_dir() {
            return Err(KakapoVgError::InvalidPath(
                "Export destination cannot overwrite a directory or symbolic link.".to_string(),
            ));
        }
    }

    Ok(final_path)
}

fn is_public_ipv4(ip: Ipv4Addr) -> bool {
    let octets = ip.octets();
    let is_cgnat = octets[0] == 100 && (octets[1] & 0b1100_0000) == 64;
    let is_benchmark = octets[0] == 198 && (octets[1] == 18 || octets[1] == 19);
    !(ip.is_loopback()
        || ip.is_private()
        || ip.is_link_local()
        || ip.is_unspecified()
        || ip.is_broadcast()
        || ip.is_documentation()
        || ip.is_multicast()
        || is_cgnat
        || is_benchmark)
}

fn is_public_ipv6(ip: Ipv6Addr) -> bool {
    if let Some(v4) = ip.to_ipv4_mapped() {
        return is_public_ipv4(v4);
    }
    let seg0 = ip.segments()[0];
    let is_unique_local = (seg0 & 0xfe00) == 0xfc00;
    let is_unicast_link_local = (seg0 & 0xffc0) == 0xfe80;
    !(ip.is_loopback()
        || ip.is_unspecified()
        || ip.is_multicast()
        || is_unique_local
        || is_unicast_link_local)
}

/// Validate a public HTTPS external URL before opening it in the system browser.
pub fn validate_external_https_url(raw: &str) -> Result<String, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > 2048 {
        return Err(KakapoVgError::InvalidUrl(
            "External URL must be between 1 and 2048 characters.".to_string(),
        ));
    }
    if trimmed
        .chars()
        .any(|c| (c as u32) < 32 || (c as u32) == 127 || c.is_whitespace())
    {
        return Err(KakapoVgError::InvalidUrl(
            "External URL contains disallowed whitespace or control characters.".to_string(),
        ));
    }

    let parsed = Url::parse(trimmed)
        .map_err(|_| KakapoVgError::InvalidUrl("External URL is not a valid URL.".to_string()))?;

    if parsed.scheme() != "https" {
        return Err(KakapoVgError::InvalidUrl(
            "Only public https:// URLs can be opened externally.".to_string(),
        ));
    }
    if !parsed.username().is_empty() || parsed.password().is_some() {
        return Err(KakapoVgError::InvalidUrl(
            "External URLs with embedded credentials are not permitted.".to_string(),
        ));
    }
    if let Some(port) = parsed.port() {
        if port != 443 {
            return Err(KakapoVgError::InvalidUrl(
                "Only standard HTTPS port 443 URLs can be opened externally.".to_string(),
            ));
        }
    }

    match parsed.host() {
        Some(Host::Domain(domain)) => {
            let lower = domain.trim_end_matches('.').to_ascii_lowercase();
            let blocked_exact = matches!(
                lower.as_str(),
                "localhost"
                    | "localhost.localdomain"
                    | "ip6-localhost"
                    | "ip6-loopback"
                    | "metadata.google.internal"
                    | "metadata"
            );
            let blocked_suffix = lower.ends_with(".local")
                || lower.ends_with(".localhost")
                || lower.ends_with(".internal")
                || lower.ends_with(".home.arpa");
            if blocked_exact || blocked_suffix || !lower.contains('.') {
                return Err(KakapoVgError::InvalidUrl(
                    "Localhost, private network, and single-label hosts cannot be opened."
                        .to_string(),
                ));
            }
        }
        Some(Host::Ipv4(ip)) => {
            if !is_public_ipv4(ip) {
                return Err(KakapoVgError::InvalidUrl(
                    "Private, loopback, and link-local IPv4 addresses cannot be opened."
                        .to_string(),
                ));
            }
        }
        Some(Host::Ipv6(ip)) => {
            if !is_public_ipv6(ip) {
                return Err(KakapoVgError::InvalidUrl(
                    "Private, loopback, and link-local IPv6 addresses cannot be opened."
                        .to_string(),
                ));
            }
        }
        None => {
            return Err(KakapoVgError::InvalidUrl(
                "External URL must include a public hostname.".to_string(),
            ));
        }
    }

    Ok(parsed.to_string())
}

/// Validate a sidecar-resolved local keyframe image path before revealing it in Finder/Explorer.
pub fn validate_local_frame_reveal_path(raw: &str) -> Result<PathBuf, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.contains('\0') || trimmed.chars().any(|c| (c as u32) < 32) {
        return Err(KakapoVgError::InvalidPath(
            "Keyframe path is empty or contains disallowed characters.".to_string(),
        ));
    }
    let path = Path::new(trimmed);
    if !path.is_absolute() {
        return Err(KakapoVgError::InvalidPath(
            "Keyframe path must be absolute.".to_string(),
        ));
    }
    let canonical = std::fs::canonicalize(path).map_err(|_| {
        KakapoVgError::InvalidPath("Extracted keyframe file no longer exists on disk.".to_string())
    })?;
    let meta = std::fs::metadata(&canonical).map_err(|_| {
        KakapoVgError::InvalidPath("Unable to inspect extracted keyframe file.".to_string())
    })?;
    if !meta.is_file() {
        return Err(KakapoVgError::InvalidPath(
            "Resolved keyframe path is not a regular file.".to_string(),
        ));
    }
    let valid_ext = canonical
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| {
            e.eq_ignore_ascii_case("jpg")
                || e.eq_ignore_ascii_case("jpeg")
                || e.eq_ignore_ascii_case("png")
        })
        .unwrap_or(false);
    if !valid_ext {
        return Err(KakapoVgError::InvalidPath(
            "Only extracted JPEG/PNG keyframe files can be revealed.".to_string(),
        ));
    }
    Ok(canonical)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn generated_token_is_64_hex_chars_and_redacted() {
        let token = AuthToken::generate();
        assert_eq!(token.expose().len(), 64);
        assert!(token.expose().chars().all(|c| c.is_ascii_hexdigit()));
        let debug_str = format!("{:?}", token);
        assert_eq!(debug_str, "AuthToken([REDACTED])");
        assert!(!debug_str.contains(token.expose()));
    }

    #[test]
    fn rejects_empty_relative_and_null_byte_paths() {
        assert!(validate_local_video_path("").is_err());
        assert!(validate_local_video_path("relative/video.mp4").is_err());
        assert!(validate_local_video_path("/tmp/bad\0video.mp4").is_err());
        assert!(validate_local_audio_path("").is_err());
        assert!(validate_local_audio_path("relative/track.mp3").is_err());
        assert!(validate_local_audio_path("/tmp/bad\0track.mp3").is_err());
    }

    #[test]
    fn validates_local_onnx_model_paths() {
        assert!(validate_local_model_path("").is_err());
        assert!(validate_local_model_path("relative/model.onnx").is_err());
        assert!(validate_local_model_path("/tmp/bad\0model.onnx").is_err());
        assert!(validate_local_model_path("/tmp/weights.pt").is_err());

        let temp_dir = std::env::temp_dir().join(format!(
            "kakapo-vg-rust-test-{}",
            std::process::id()
        ));
        let _ = std::fs::create_dir_all(&temp_dir);
        let onnx_file = temp_dir.join("sample.onnx");
        let txt_file = temp_dir.join("sample.txt");
        std::fs::write(&onnx_file, b"onnx-bytes").expect("write sample onnx");
        std::fs::write(&txt_file, b"text-bytes").expect("write sample txt");

        assert!(validate_local_model_path(&onnx_file.to_string_lossy()).is_ok());
        assert!(validate_local_model_path(&txt_file.to_string_lossy()).is_err());

        let _ = std::fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn validates_local_report_export_paths() {
        let dir = std::env::temp_dir().join(format!(
            "kakapo-vg-export-path-test-{}",
            std::process::id()
        ));
        let _ = std::fs::create_dir_all(&dir);

        let pdf_dest = dir.join("report.pdf");
        let md_dest = dir.join("report.md");
        assert!(validate_local_export_path(pdf_dest.to_str().unwrap(), "pdf").is_ok());
        assert!(validate_local_export_path(md_dest.to_str().unwrap(), "md").is_ok());
        assert!(validate_local_export_path(md_dest.to_str().unwrap(), "pdf").is_err());
        assert!(validate_local_export_path("relative/report.pdf", "pdf").is_err());
        assert!(validate_local_export_path("/nonexistent_dir_xyz_99/report.pdf", "pdf").is_err());
        assert!(validate_local_export_path("/tmp/bad\0report.pdf", "pdf").is_err());

        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn validates_external_https_urls_strictly() {
        assert!(validate_external_https_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ").is_ok());
        assert!(validate_external_https_url("https://lens.google.com/").is_ok());
        assert!(validate_external_https_url("https://tineye.com/").is_ok());

        assert!(validate_external_https_url("http://www.youtube.com/watch?v=abc").is_err());
        assert!(validate_external_https_url("file:///etc/passwd").is_err());
        assert!(validate_external_https_url("javascript:alert(1)").is_err());
        assert!(validate_external_https_url("https://localhost/admin").is_err());
        assert!(validate_external_https_url("https://127.0.0.1/internal").is_err());
        assert!(validate_external_https_url("https://169.254.169.254/latest/meta-data").is_err());
        assert!(validate_external_https_url("https://192.168.1.10/").is_err());
        assert!(validate_external_https_url("https://[::1]/").is_err());
        assert!(validate_external_https_url("https://user:pass@example.com/").is_err());
        assert!(validate_external_https_url("https://example.com:8443/").is_err());
    }

    #[test]
    fn validates_local_frame_reveal_paths() {
        let dir = std::env::temp_dir().join(format!(
            "kakapo-vg-frame-reveal-test-{}",
            std::process::id()
        ));
        let _ = std::fs::create_dir_all(&dir);
        let jpg = dir.join("frame_001.jpg");
        let exe = dir.join("script.sh");
        std::fs::write(&jpg, b"\xff\xd8\xff\xe0").expect("write jpg");
        std::fs::write(&exe, b"#!/bin/sh").expect("write sh");

        assert!(validate_local_frame_reveal_path(jpg.to_str().unwrap()).is_ok());
        assert!(validate_local_frame_reveal_path(exe.to_str().unwrap()).is_err());
        assert!(validate_local_frame_reveal_path(dir.to_str().unwrap()).is_err());
        assert!(validate_local_frame_reveal_path("relative/frame.jpg").is_err());

        let _ = std::fs::remove_dir_all(&dir);
    }
}
