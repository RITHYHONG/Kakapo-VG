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
    }
}
