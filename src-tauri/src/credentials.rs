use std::fmt;

use serde::Serialize;

use crate::error::KakapoVgError;

const KEYRING_SERVICE: &str = "com.kakapovg.desktop";

/// Fixed allowlist of optional online discovery credential slots stored in OS Keychain.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum CredentialProvider {
    YouTubeDataApi,
    AcoustId,
}

impl CredentialProvider {
    pub fn from_str_strict(raw: &str) -> Result<Self, KakapoVgError> {
        match raw.trim() {
            "youtube_data_api" => Ok(Self::YouTubeDataApi),
            "acoustid" => Ok(Self::AcoustId),
            _ => Err(KakapoVgError::CredentialError(
                "Unsupported discovery credential provider.".to_string(),
            )),
        }
    }

    pub fn account_name(self) -> &'static str {
        match self {
            Self::YouTubeDataApi => "youtube_data_api_v3",
            Self::AcoustId => "acoustid_api_v2",
        }
    }
}

/// Redacted wrapper for an API key read transiently from OS Keychain.
#[derive(Clone)]
pub struct SecretKey(String);

impl SecretKey {
    pub fn new(value: String) -> Self {
        Self(value)
    }

    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl fmt::Debug for SecretKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("SecretKey([REDACTED])")
    }
}

/// Non-secret boolean status returned to the WebView UI.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct DiscoveryCredentialsStatus {
    pub youtube_configured: bool,
    pub acoustid_configured: bool,
}

/// Validate a user-supplied third-party API key before writing it to OS Keychain.
pub fn validate_api_key(raw: &str) -> Result<String, KakapoVgError> {
    let trimmed = raw.trim();
    if trimmed.len() < 8 || trimmed.len() > 256 {
        return Err(KakapoVgError::CredentialError(
            "API key must be between 8 and 256 characters.".to_string(),
        ));
    }
    if !trimmed.chars().all(|c| c.is_ascii_graphic()) {
        return Err(KakapoVgError::CredentialError(
            "API key must contain printable ASCII characters without spaces or control characters."
                .to_string(),
        ));
    }
    Ok(trimmed.to_string())
}

pub trait CredentialStore: Send + Sync {
    fn get(&self, provider: CredentialProvider) -> Result<Option<SecretKey>, KakapoVgError>;
    fn set(&self, provider: CredentialProvider, raw_value: &str) -> Result<(), KakapoVgError>;
    fn delete(&self, provider: CredentialProvider) -> Result<(), KakapoVgError>;

    fn status(&self) -> Result<DiscoveryCredentialsStatus, KakapoVgError> {
        let youtube_configured = self.get(CredentialProvider::YouTubeDataApi)?.is_some();
        let acoustid_configured = self.get(CredentialProvider::AcoustId)?.is_some();
        Ok(DiscoveryCredentialsStatus {
            youtube_configured,
            acoustid_configured,
        })
    }
}

/// Native OS credential store backed by macOS Keychain / Windows Credential Manager.
#[derive(Default)]
pub struct OsKeyringStore;

impl CredentialStore for OsKeyringStore {
    fn get(&self, provider: CredentialProvider) -> Result<Option<SecretKey>, KakapoVgError> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, provider.account_name()).map_err(|_| {
            KakapoVgError::CredentialError("Unable to access OS credential store.".to_string())
        })?;
        match entry.get_password() {
            Ok(secret) if !secret.trim().is_empty() => Ok(Some(SecretKey::new(secret))),
            Ok(_) | Err(keyring::Error::NoEntry) => Ok(None),
            Err(_) => Err(KakapoVgError::CredentialError(
                "Unable to read discovery key from OS credential store.".to_string(),
            )),
        }
    }

    fn set(&self, provider: CredentialProvider, raw_value: &str) -> Result<(), KakapoVgError> {
        let cleaned = validate_api_key(raw_value)?;
        let entry = keyring::Entry::new(KEYRING_SERVICE, provider.account_name()).map_err(|_| {
            KakapoVgError::CredentialError("Unable to access OS credential store.".to_string())
        })?;
        entry.set_password(&cleaned).map_err(|_| {
            KakapoVgError::CredentialError(
                "Unable to save discovery key to OS credential store.".to_string(),
            )
        })
    }

    fn delete(&self, provider: CredentialProvider) -> Result<(), KakapoVgError> {
        let entry = keyring::Entry::new(KEYRING_SERVICE, provider.account_name()).map_err(|_| {
            KakapoVgError::CredentialError("Unable to access OS credential store.".to_string())
        })?;
        match entry.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(_) => Err(KakapoVgError::CredentialError(
                "Unable to remove discovery key from OS credential store.".to_string(),
            )),
        }
    }
}

#[cfg(test)]
mod tests {
    use std::collections::HashMap;
    use std::sync::Mutex;

    use super::*;

    #[derive(Default)]
    struct InMemoryCredentialStore {
        entries: Mutex<HashMap<CredentialProvider, String>>,
    }

    impl CredentialStore for InMemoryCredentialStore {
        fn get(&self, provider: CredentialProvider) -> Result<Option<SecretKey>, KakapoVgError> {
            let guard = self.entries.lock().expect("lock credential map");
            Ok(guard.get(&provider).cloned().map(SecretKey::new))
        }

        fn set(&self, provider: CredentialProvider, raw_value: &str) -> Result<(), KakapoVgError> {
            let cleaned = validate_api_key(raw_value)?;
            let mut guard = self.entries.lock().expect("lock credential map");
            guard.insert(provider, cleaned);
            Ok(())
        }

        fn delete(&self, provider: CredentialProvider) -> Result<(), KakapoVgError> {
            let mut guard = self.entries.lock().expect("lock credential map");
            guard.remove(&provider);
            Ok(())
        }
    }

    #[test]
    fn secret_key_debug_is_redacted() {
        let secret = SecretKey::new("AIzaSyFakeKeyForUnitTest12345".to_string());
        let formatted = format!("{secret:?}");
        assert_eq!(formatted, "SecretKey([REDACTED])");
        assert!(!formatted.contains("AIzaSyFakeKeyForUnitTest12345"));
    }

    #[test]
    fn validates_provider_and_api_key_rules() {
        assert_eq!(
            CredentialProvider::from_str_strict("youtube_data_api").unwrap(),
            CredentialProvider::YouTubeDataApi
        );
        assert_eq!(
            CredentialProvider::from_str_strict("acoustid").unwrap(),
            CredentialProvider::AcoustId
        );
        assert!(CredentialProvider::from_str_strict("arbitrary").is_err());

        assert!(validate_api_key("short").is_err());
        assert!(validate_api_key("has space inside").is_err());
        assert!(validate_api_key("bad\nnewlineKey").is_err());
        assert_eq!(
            validate_api_key("  valid_key_12345678  ").unwrap(),
            "valid_key_12345678"
        );
    }

    #[test]
    fn in_memory_credential_store_tracks_configured_status() {
        let store = InMemoryCredentialStore::default();
        assert_eq!(
            store.status().unwrap(),
            DiscoveryCredentialsStatus {
                youtube_configured: false,
                acoustid_configured: false,
            }
        );

        store
            .set(CredentialProvider::YouTubeDataApi, "yt_key_example_123456")
            .unwrap();
        assert_eq!(
            store.status().unwrap(),
            DiscoveryCredentialsStatus {
                youtube_configured: true,
                acoustid_configured: false,
            }
        );
        assert_eq!(
            store
                .get(CredentialProvider::YouTubeDataApi)
                .unwrap()
                .unwrap()
                .expose(),
            "yt_key_example_123456"
        );

        store.delete(CredentialProvider::YouTubeDataApi).unwrap();
        store.delete(CredentialProvider::YouTubeDataApi).unwrap();
        assert!(!store.status().unwrap().youtube_configured);
    }
}
