use serde::Serialize;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum KakapoVgError {
    #[error("Local engine is unavailable: {0}")]
    SidecarUnavailable(String),

    #[error("Invalid file path: {0}")]
    InvalidPath(String),

    #[error("Invalid external URL: {0}")]
    InvalidUrl(String),

    #[error("OS credential store error: {0}")]
    CredentialError(String),

    #[error("IPC transport error: {0}")]
    IpcTransport(String),

    #[error("Engine operation error ({code}): {message}")]
    EngineError {
        code: String,
        message: String,
        retryable: bool,
    },
}

#[derive(Debug, Serialize)]
pub struct CommandErrorPayload {
    pub code: String,
    pub message: String,
    pub retryable: bool,
}

impl From<KakapoVgError> for CommandErrorPayload {
    fn from(err: KakapoVgError) -> Self {
        match err {
            KakapoVgError::SidecarUnavailable(msg) => Self {
                code: "SIDECAR_UNAVAILABLE".to_string(),
                message: msg,
                retryable: true,
            },
            KakapoVgError::InvalidPath(msg) => Self {
                code: "INVALID_PATH".to_string(),
                message: msg,
                retryable: false,
            },
            KakapoVgError::InvalidUrl(msg) => Self {
                code: "INVALID_URL".to_string(),
                message: msg,
                retryable: false,
            },
            KakapoVgError::CredentialError(msg) => Self {
                code: "CREDENTIAL_STORE_ERROR".to_string(),
                message: msg,
                retryable: false,
            },
            KakapoVgError::IpcTransport(msg) => Self {
                code: "IPC_TRANSPORT_ERROR".to_string(),
                message: msg,
                retryable: true,
            },
            KakapoVgError::EngineError {
                code,
                message,
                retryable,
            } => Self {
                code,
                message,
                retryable,
            },
        }
    }
}
