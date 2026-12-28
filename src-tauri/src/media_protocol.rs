use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::time::Duration;

use reqwest::Method;
use serde::Deserialize;
use tauri::http::{header, HeaderValue, Method as HttpMethod, Request, Response, StatusCode};
use tauri::{AppHandle, Manager, UriSchemeResponder};

use crate::commands::AppState;

pub const MEDIA_SCHEME: &str = "kakapomedia";
const MAX_RANGE_CHUNK_BYTES: u64 = 2 * 1024 * 1024; // 2 MiB per 206 chunk
const MAX_UNRANGED_BODY_BYTES: u64 = 16 * 1024 * 1024; // 16 MiB cap for un-ranged responses

const ALLOWED_LOCAL_ORIGINS: &[&str] = &[
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
];

#[derive(Debug, Deserialize)]
struct ResolvedMediaDescriptor {
    file_path: String,
    mime_type: String,
    file_size_bytes: u64,
    etag: String,
}

#[derive(Debug, PartialEq, Eq)]
pub enum RangeParseError {
    Malformed,
    Unsatisfiable,
}

pub fn is_valid_media_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

/// Strictly parse allowlisted ID-only media routes (never accepts filesystem paths).
pub fn parse_media_route(raw_path: &str) -> Option<(&'static str, String)> {
    let trimmed = raw_path.trim_start_matches('/');
    let segments: Vec<&str> = trimmed.split('/').filter(|s| !s.is_empty()).collect();

    match segments.as_slice() {
        ["videos", id, "thumbnail"] if is_valid_media_id(id) => Some(("thumbnail", (*id).to_string())),
        ["videos", id, "stream"] if is_valid_media_id(id) => Some(("stream", (*id).to_string())),
        ["frames", id] if is_valid_media_id(id) => Some(("frame", (*id).to_string())),
        _ => None,
    }
}

/// Parse an RFC 9110 single byte-range header and cap chunk length to protect 8 GB RAM hosts.
pub fn parse_byte_range(
    header_value: &str,
    total_size: u64,
    max_chunk: u64,
) -> Result<(u64, u64), RangeParseError> {
    if total_size == 0 || max_chunk == 0 {
        return Err(RangeParseError::Unsatisfiable);
    }

    let trimmed = header_value.trim();
    let spec = trimmed
        .strip_prefix("bytes=")
        .ok_or(RangeParseError::Malformed)?;

    let first_range = spec.split(',').next().unwrap_or("").trim();
    let (start_str, end_str) = first_range
        .split_once('-')
        .ok_or(RangeParseError::Malformed)?;

    let last_byte = total_size - 1;

    if start_str.is_empty() {
        // Suffix byte range: bytes=-N
        let suffix_len: u64 = end_str.trim().parse().map_err(|_| RangeParseError::Malformed)?;
        if suffix_len == 0 {
            return Err(RangeParseError::Unsatisfiable);
        }
        let start = total_size.saturating_sub(suffix_len);
        let end = last_byte.min(start.saturating_add(max_chunk - 1));
        return Ok((start, end));
    }

    let start: u64 = start_str.trim().parse().map_err(|_| RangeParseError::Malformed)?;
    if start >= total_size {
        return Err(RangeParseError::Unsatisfiable);
    }

    let requested_end = if end_str.trim().is_empty() {
        last_byte
    } else {
        let parsed_end: u64 = end_str.trim().parse().map_err(|_| RangeParseError::Malformed)?;
        if parsed_end < start {
            return Err(RangeParseError::Unsatisfiable);
        }
        parsed_end.min(last_byte)
    };

    let capped_end = requested_end.min(start.saturating_add(max_chunk - 1));
    Ok((start, capped_end))
}

pub fn read_file_range(path: &Path, start: u64, end_inclusive: u64) -> std::io::Result<Vec<u8>> {
    let len = end_inclusive.saturating_sub(start).saturating_add(1);
    let mut file = File::open(path)?;
    file.seek(SeekFrom::Start(start))?;
    let mut buf = Vec::with_capacity(len.min(MAX_UNRANGED_BODY_BYTES) as usize);
    file.take(len).read_to_end(&mut buf)?;
    Ok(buf)
}

fn allowed_cors_origin(request: &Request<Vec<u8>>) -> Option<String> {
    let origin = request.headers().get(header::ORIGIN)?.to_str().ok()?;
    if ALLOWED_LOCAL_ORIGINS.contains(&origin) {
        Some(origin.to_string())
    } else {
        None
    }
}

fn apply_cors(
    mut builder: tauri::http::response::Builder,
    cors_origin: Option<&str>,
) -> tauri::http::response::Builder {
    if let Some(origin) = cors_origin {
        builder = builder
            .header(header::ACCESS_CONTROL_ALLOW_ORIGIN, origin)
            .header(header::ACCESS_CONTROL_ALLOW_METHODS, "GET, HEAD, OPTIONS")
            .header(header::ACCESS_CONTROL_ALLOW_HEADERS, "Range")
            .header(
                header::ACCESS_CONTROL_EXPOSE_HEADERS,
                "Content-Range, Content-Length, Accept-Ranges, ETag",
            )
            .header(header::VARY, "Origin");
    }
    builder
}

fn simple_response(status: StatusCode, body: &'static [u8], cors_origin: Option<&str>) -> Response<Vec<u8>> {
    let builder = apply_cors(Response::builder().status(status), cors_origin)
        .header(header::CONTENT_TYPE, "text/plain; charset=utf-8")
        .header(header::CONTENT_LENGTH, body.len());
    builder
        .body(body.to_vec())
        .unwrap_or_else(|_| Response::new(Vec::new()))
}

pub fn handle_media_request(
    app_handle: AppHandle,
    request: Request<Vec<u8>>,
    responder: UriSchemeResponder,
) {
    let cors_origin = allowed_cors_origin(&request);

    if request.method() == HttpMethod::OPTIONS {
        let resp = apply_cors(Response::builder().status(StatusCode::NO_CONTENT), cors_origin.as_deref())
            .body(Vec::new())
            .unwrap_or_else(|_| Response::new(Vec::new()));
        responder.respond(resp);
        return;
    }

    let is_head = request.method() == HttpMethod::HEAD;
    if request.method() != HttpMethod::GET && !is_head {
        responder.respond(simple_response(
            StatusCode::METHOD_NOT_ALLOWED,
            b"Method not allowed",
            cors_origin.as_deref(),
        ));
        return;
    }

    let Some((kind, item_id)) = parse_media_route(request.uri().path()) else {
        responder.respond(simple_response(
            StatusCode::NOT_FOUND,
            b"Media resource not found",
            cors_origin.as_deref(),
        ));
        return;
    };

    let range_header = request
        .headers()
        .get(header::RANGE)
        .and_then(|v| v.to_str().ok())
        .map(str::to_string);

    tauri::async_runtime::spawn(async move {
        let resp = serve_resolved_media(
            &app_handle,
            kind,
            &item_id,
            is_head,
            range_header.as_deref(),
            cors_origin.as_deref(),
        )
        .await;
        responder.respond(resp);
    });
}

async fn serve_resolved_media(
    app_handle: &AppHandle,
    kind: &'static str,
    item_id: &str,
    is_head: bool,
    range_header: Option<&str>,
    cors_origin: Option<&str>,
) -> Response<Vec<u8>> {
    let Some(state) = app_handle.try_state::<AppState>() else {
        return simple_response(StatusCode::SERVICE_UNAVAILABLE, b"Engine not initialized", cors_origin);
    };

    let Ok((port, token)) = state.sidecar.ensure_running().await else {
        return simple_response(StatusCode::SERVICE_UNAVAILABLE, b"Local engine unavailable", cors_origin);
    };

    let resolve_path = format!("/v1/media/resolve/{kind}/{item_id}");
    let envelope = match state
        .client
        .request_json(
            port,
            &token,
            Method::GET,
            &resolve_path,
            None,
            Duration::from_secs(10),
        )
        .await
    {
        Ok(val) => val,
        Err(_) => {
            return simple_response(StatusCode::NOT_FOUND, b"Media asset unavailable", cors_origin);
        }
    };

    let Some(data_val) = envelope.get("data").cloned() else {
        return simple_response(StatusCode::NOT_FOUND, b"Media descriptor missing", cors_origin);
    };
    let Ok(descriptor) = serde_json::from_value::<ResolvedMediaDescriptor>(data_val) else {
        return simple_response(StatusCode::INTERNAL_SERVER_ERROR, b"Invalid media descriptor", cors_origin);
    };

    let total_size = descriptor.file_size_bytes;
    if total_size == 0 {
        return simple_response(StatusCode::NOT_FOUND, b"Empty media asset", cors_origin);
    }

    let file_path = PathBuf::from(&descriptor.file_path);
    let mime = descriptor.mime_type;
    let etag_header = format!("\"{}\"", descriptor.etag);

    if let Some(raw_range) = range_header {
        match parse_byte_range(raw_range, total_size, MAX_RANGE_CHUNK_BYTES) {
            Ok((start, end)) => {
                let body = if is_head {
                    Vec::new()
                } else {
                    match tokio::task::spawn_blocking(move || read_file_range(&file_path, start, end)).await {
                        Ok(Ok(bytes)) => bytes,
                        _ => {
                            return simple_response(
                                StatusCode::INTERNAL_SERVER_ERROR,
                                b"Failed to read media range",
                                cors_origin,
                            );
                        }
                    }
                };
                let actual_len = if is_head {
                    end.saturating_sub(start).saturating_add(1)
                } else {
                    body.len() as u64
                };
                let actual_end = if actual_len > 0 {
                    start.saturating_add(actual_len - 1)
                } else {
                    end
                };
                let content_range = format!("bytes {start}-{actual_end}/{total_size}");
                let builder = apply_cors(Response::builder().status(StatusCode::PARTIAL_CONTENT), cors_origin)
                    .header(header::CONTENT_TYPE, mime)
                    .header(header::ACCEPT_RANGES, "bytes")
                    .header(header::CONTENT_RANGE, content_range)
                    .header(header::CONTENT_LENGTH, actual_len)
                    .header(header::CACHE_CONTROL, "private, max-age=60")
                    .header(
                        header::ETAG,
                        HeaderValue::from_str(&etag_header)
                            .unwrap_or_else(|_| HeaderValue::from_static("\"0\"")),
                    );
                return builder.body(body).unwrap_or_else(|_| Response::new(Vec::new()));
            }
            Err(RangeParseError::Unsatisfiable) => {
                let builder = apply_cors(
                    Response::builder().status(StatusCode::RANGE_NOT_SATISFIABLE),
                    cors_origin,
                )
                .header(header::CONTENT_RANGE, format!("bytes */{total_size}"))
                .header(header::CONTENT_LENGTH, 0);
                return builder.body(Vec::new()).unwrap_or_else(|_| Response::new(Vec::new()));
            }
            Err(RangeParseError::Malformed) => {
                return simple_response(StatusCode::BAD_REQUEST, b"Malformed Range header", cors_origin);
            }
        }
    }

    // Un-ranged request: cap large video files to a safe initial 206 chunk to protect RAM
    if total_size > MAX_UNRANGED_BODY_BYTES {
        let end = (total_size - 1).min(MAX_RANGE_CHUNK_BYTES - 1);
        let body = if is_head {
            Vec::new()
        } else {
            match tokio::task::spawn_blocking(move || read_file_range(&file_path, 0, end)).await {
                Ok(Ok(bytes)) => bytes,
                _ => {
                    return simple_response(
                        StatusCode::INTERNAL_SERVER_ERROR,
                        b"Failed to read media chunk",
                        cors_origin,
                    );
                }
            }
        };
        let actual_len = if is_head { end + 1 } else { body.len() as u64 };
        let builder = apply_cors(Response::builder().status(StatusCode::PARTIAL_CONTENT), cors_origin)
            .header(header::CONTENT_TYPE, mime)
            .header(header::ACCEPT_RANGES, "bytes")
            .header(header::CONTENT_RANGE, format!("bytes 0-{}/{total_size}", actual_len.saturating_sub(1)))
            .header(header::CONTENT_LENGTH, actual_len)
            .header(header::CACHE_CONTROL, "private, max-age=60");
        return builder.body(body).unwrap_or_else(|_| Response::new(Vec::new()));
    }

    let body = if is_head {
        Vec::new()
    } else {
        let end = total_size - 1;
        match tokio::task::spawn_blocking(move || read_file_range(&file_path, 0, end)).await {
            Ok(Ok(bytes)) => bytes,
            _ => {
                return simple_response(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    b"Failed to read media asset",
                    cors_origin,
                );
            }
        }
    };

    let content_len = if is_head { total_size } else { body.len() as u64 };
    let builder = apply_cors(Response::builder().status(StatusCode::OK), cors_origin)
        .header(header::CONTENT_TYPE, mime)
        .header(header::ACCEPT_RANGES, "bytes")
        .header(header::CONTENT_LENGTH, content_len)
        .header(header::CACHE_CONTROL, "private, max-age=60")
        .header(
            header::ETAG,
            HeaderValue::from_str(&etag_header)
                .unwrap_or_else(|_| HeaderValue::from_static("\"0\"")),
        );
    builder.body(body).unwrap_or_else(|_| Response::new(Vec::new()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    #[test]
    fn route_parser_accepts_only_allowlisted_id_routes() {
        assert_eq!(
            parse_media_route("/videos/abc-123/thumbnail"),
            Some(("thumbnail", "abc-123".to_string()))
        );
        assert_eq!(
            parse_media_route("/videos/abc-123/stream"),
            Some(("stream", "abc-123".to_string()))
        );
        assert_eq!(
            parse_media_route("/frames/frm_987"),
            Some(("frame", "frm_987".to_string()))
        );
        assert_eq!(parse_media_route("/videos/../etc/passwd"), None);
        assert_eq!(parse_media_route("/videos/id%2f..%2fsecret/stream"), None);
        assert_eq!(parse_media_route("/etc/passwd"), None);
        assert_eq!(parse_media_route("/videos/abc/unknown"), None);
    }

    #[test]
    fn byte_range_parser_handles_probe_open_suffix_and_chunk_capping() {
        // WKWebView initial probe: bytes=0-1
        assert_eq!(parse_byte_range("bytes=0-1", 10_000, 2048), Ok((0, 1)));
        // Open-ended range capped at max_chunk
        assert_eq!(parse_byte_range("bytes=100-", 10_000, 1024), Ok((100, 1123)));
        // Open-ended range near EOF
        assert_eq!(parse_byte_range("bytes=9500-", 10_000, 1024), Ok((9500, 9999)));
        // Suffix range
        assert_eq!(parse_byte_range("bytes=-500", 10_000, 1024), Ok((9500, 9999)));
        // Unsatisfiable out-of-bounds range
        assert_eq!(
            parse_byte_range("bytes=10000-10010", 10_000, 1024),
            Err(RangeParseError::Unsatisfiable)
        );
        // Reversed range
        assert_eq!(
            parse_byte_range("bytes=500-100", 10_000, 1024),
            Err(RangeParseError::Unsatisfiable)
        );
        // Malformed unit
        assert_eq!(
            parse_byte_range("items=0-1", 10_000, 1024),
            Err(RangeParseError::Malformed)
        );
    }

    #[test]
    fn read_file_range_returns_exact_byte_slice() {
        let tmp = std::env::temp_dir().join(format!("kakapo-vg-range-{}.bin", uuid::Uuid::new_v4()));
        {
            let mut f = File::create(&tmp).expect("create temp range file");
            f.write_all(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
                .expect("write test bytes");
        }

        let slice = read_file_range(&tmp, 10, 15).expect("read exact slice");
        assert_eq!(slice, b"ABCDEF");

        let _ = std::fs::remove_file(&tmp);
    }
}
