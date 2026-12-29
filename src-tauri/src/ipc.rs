use std::time::Duration;

use reqwest::{Client, Method};
use serde_json::Value;
use uuid::Uuid;

use crate::error::KakapoVgError;
use crate::security::AuthToken;

const TOKEN_HEADER: &str = "X-KakapoVG-Token";
const REQUEST_ID_HEADER: &str = "X-Request-ID";
const CORRELATION_ID_HEADER: &str = "X-Correlation-ID";

#[derive(Clone)]
pub struct EngineClient {
    http: Client,
}

impl EngineClient {
    pub fn new() -> Result<Self, KakapoVgError> {
        let http = Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(5))
            .build()
            .map_err(|err| KakapoVgError::IpcTransport(format!("HTTP client init failed: {err}")))?;
        Ok(Self { http })
    }

    pub async fn request_json(
        &self,
        port: u16,
        token: &AuthToken,
        method: Method,
        path: &str,
        body: Option<Value>,
        timeout: Duration,
    ) -> Result<Value, KakapoVgError> {
        self.request_json_with_headers(port, token, method, path, body, timeout, &[])
            .await
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn request_json_with_headers(
        &self,
        port: u16,
        token: &AuthToken,
        method: Method,
        path: &str,
        body: Option<Value>,
        timeout: Duration,
        extra_headers: &[(&str, &str)],
    ) -> Result<Value, KakapoVgError> {
        let url = format!("http://127.0.0.1:{port}{path}");
        let req_id = Uuid::new_v4().to_string();
        let corr_id = Uuid::new_v4().to_string();

        let mut req = self
            .http
            .request(method, &url)
            .timeout(timeout)
            .header(TOKEN_HEADER, token.expose())
            .header(REQUEST_ID_HEADER, &req_id)
            .header(CORRELATION_ID_HEADER, &corr_id);

        for (header_name, header_val) in extra_headers {
            req = req.header(*header_name, *header_val);
        }

        if let Some(payload) = body {
            req = req.json(&payload);
        }

        let response = req
            .send()
            .await
            .map_err(|err| KakapoVgError::IpcTransport(format!("Sidecar IPC request failed: {err}")))?;

        let status = response.status();
        let envelope: Value = response.json().await.map_err(|err| {
            KakapoVgError::IpcTransport(format!("Invalid JSON envelope from sidecar: {err}"))
        })?;

        let ok = envelope
            .get("ok")
            .and_then(Value::as_bool)
            .unwrap_or(status.is_success());

        if ok {
            return Ok(envelope);
        }

        let err_obj = envelope.get("error");
        let code = err_obj
            .and_then(|e| e.get("code"))
            .and_then(Value::as_str)
            .unwrap_or("ENGINE_ERROR")
            .to_string();
        let message = err_obj
            .and_then(|e| e.get("message"))
            .and_then(Value::as_str)
            .unwrap_or("Local engine returned an error.")
            .to_string();
        let retryable = err_obj
            .and_then(|e| e.get("retryable"))
            .and_then(Value::as_bool)
            .unwrap_or(false);

        Err(KakapoVgError::EngineError {
            code,
            message,
            retryable,
        })
    }
}
