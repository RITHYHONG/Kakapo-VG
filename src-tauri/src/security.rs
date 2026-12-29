use std::fmt;
use std::path::{Path, PathBuf};

use rand::rngs::OsRng;
use rand::RngCore;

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
}
