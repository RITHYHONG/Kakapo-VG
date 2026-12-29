"""Offline mocked tests for M9 Online Discovery: privacy gates, SSRF, providers & reports."""

from __future__ import annotations

import json
import secrets
import shutil
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from kakapo_vg_engine.api.app import EngineRuntime, create_engine_app
from kakapo_vg_engine.config import EngineConfig
from kakapo_vg_engine.db.models import AudioFingerprint, ScanJob
from kakapo_vg_engine.discovery.http_client import (
    DiscoveryError,
    DiscoveryHttpClient,
    validate_public_https_url,
)
from kakapo_vg_engine.security.auth import CORRELATION_ID_HEADER, REQUEST_ID_HEADER, TOKEN_HEADER
from tests.conftest import generate_test_video


def _make_runtime_with_transport(
    tmp_path: Path,
    handler: Any,
    *,
    fpcalc_bin: str | None = None,
) -> tuple[EngineRuntime, dict[str, str]]:
    token = secrets.token_hex(32)
    config = EngineConfig(
        data_dir=tmp_path / "kakapo_m9_data",
        auth_token=token,
        allow_test_client=True,
        fpcalc_bin=fpcalc_bin,
    )
    runtime = create_engine_app(
        config,
        discovery_http_transport=httpx.MockTransport(handler),
    )
    headers = {
        TOKEN_HEADER: token,
        REQUEST_ID_HEADER: "m9-req-001",
        CORRELATION_ID_HEADER: "m9-corr-001",
    }
    return runtime, headers


def _wait_for_job(
    client: TestClient, headers: dict[str, str], job_id: str, timeout_sec: float = 45.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        resp = client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        job: dict[str, Any] = resp.json()["data"]
        if job["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            return job
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish within {timeout_sec}s")


def test_url_validation_and_ssrf_allowlist() -> None:
    assert (
        validate_public_https_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    )
    assert validate_public_https_url("https://vimeo.com/76979871") == "https://vimeo.com/76979871"

    bad_urls = [
        "",
        "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://localhost/secret",
        "https://127.0.0.1/internal",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/admin",
        "https://192.168.1.50/",
        "https://[::1]/",
        "https://user:pass@example.com/clip",
        "https://example.com:8443/clip",
        "https://intranet/clip",
        "https://foo.local/clip",
    ]
    for bad in bad_urls:
        with pytest.raises(DiscoveryError):
            validate_public_https_url(bad)

    # Non-allowlisted outbound host blocked before any socket/transport invocation
    called = False

    def _fail_transport(_req: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={})

    client = DiscoveryHttpClient(transport=httpx.MockTransport(_fail_transport))
    with pytest.raises(DiscoveryError) as exc_info:
        client.get_json("https://example.com/scrape-me")
    assert exc_info.value.code == "DISCOVERY_HOST_NOT_ALLOWED"
    assert not called

    # Redirects (302) explicitly blocked to prevent open-redirect SSRF
    redir_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(302, headers={"Location": "http://169.254.169.254/"})
        )
    )
    with pytest.raises(DiscoveryError) as redir_exc:
        redir_client.get_json("https://www.youtube.com/oembed")
    assert redir_exc.value.code == "PROVIDER_REDIRECT_BLOCKED"

    # Huge response body (> 512 KiB) blocked safely
    huge_client = DiscoveryHttpClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=b"x" * (600 * 1024)))
    )
    with pytest.raises(DiscoveryError) as huge_exc:
        huge_client.get_json("https://www.youtube.com/oembed")
    assert huge_exc.value.code == "PROVIDER_RESPONSE_TOO_LARGE"


def test_offline_by_default_blocks_all_external_discovery_calls(
    tmp_path: Path, sample_media_dir: Path
) -> None:
    network_calls: list[str] = []

    def _recording_handler(req: httpx.Request) -> httpx.Response:
        network_calls.append(str(req.url))
        return httpx.Response(200, json={})

    runtime, headers = _make_runtime_with_transport(tmp_path, _recording_handler)
    try:
        with TestClient(runtime.app) as client:
            imp = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(sample_media_dir / "sample_av.mp4"), "role": "query"},
            )
            assert imp.status_code == 200
            video_id = imp.json()["data"]["video"]["id"]

            # 1. URL metadata fetch blocked when online_discovery_enabled == False
            r_url = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "fetch_metadata": True,
                },
            )
            assert r_url.status_code == 403
            assert r_url.json()["error"]["code"] == "ONLINE_DISCOVERY_DISABLED"

            # 2. YouTube search blocked when disabled
            r_yt = client.post(
                "/v1/discovery/youtube/search",
                headers={**headers, "X-KakapoVG-YouTube-Key": "fake_test_key_123456"},
                json={"video_id": video_id, "query": "test footage"},
            )
            assert r_yt.status_code == 403
            assert r_yt.json()["error"]["code"] == "ONLINE_DISCOVERY_DISABLED"

            # 3. AcoustID lookup blocked when disabled
            r_ac = client.post(
                "/v1/discovery/acoustid/lookup",
                headers={**headers, "X-KakapoVG-AcoustID-Key": "fake_acoustid_key_123"},
                json={"video_id": video_id},
            )
            assert r_ac.status_code == 403
            assert r_ac.json()["error"]["code"] == "ONLINE_DISCOVERY_DISABLED"

            # 4. Offline manual URL attachment works cleanly with ZERO network calls
            r_manual = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={
                    "url": "https://youtu.be/dQw4w9WgXcQ",
                    "fetch_metadata": False,
                    "title": "Manual Clip Bookmark",
                    "evidence_notes": "Checked manually offline",
                },
            )
            assert r_manual.status_code == 200
            data = r_manual.json()["data"]
            assert data["metadata_fetched"] is False
            assert data["candidate"]["provider"] == "manual_url"
            assert data["candidate"]["source_url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            assert data["candidate"]["title"] == "Manual Clip Bookmark"

            assert network_calls == []
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()


def test_reference_url_oembed_enrichment_dedup_and_no_scraping(
    tmp_path: Path, sample_media_dir: Path
) -> None:
    seen_requests: list[tuple[str, dict[str, str]]] = []

    def _handler(req: httpx.Request) -> httpx.Response:
        seen_requests.append((str(req.url), dict(req.headers)))
        if req.url.host == "www.youtube.com" and req.url.path == "/oembed":
            return httpx.Response(
                200,
                json={
                    "title": "Original Documentary &amp; Aerial Footage",
                    "author_name": "Archive Studio",
                    "html": "<iframe src='https://evil.example/xss'></iframe>",
                },
            )
        if req.url.host == "www.googleapis.com" and req.url.path == "/youtube/v3/videos":
            assert req.headers.get("x-goog-api-key") == "test_yt_key_secret_9876"
            assert "key=" not in str(req.url)
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "dQw4w9WgXcQ",
                            "snippet": {
                                "title": "Original Documentary & Aerial Footage",
                                "channelTitle": "Archive Studio Official",
                                "publishedAt": "2023-04-12T10:30:00Z",
                            },
                        }
                    ]
                },
            )
        if req.url.host == "vimeo.com" and req.url.path == "/api/oembed.json":
            return httpx.Response(
                200,
                json={
                    "title": "Vimeo Short Film",
                    "author_name": "Indie Director",
                    "upload_date": "2024-01-15 12:00:00",
                    "html": "<iframe>ignored</iframe>",
                },
            )
        raise AssertionError(f"Unexpected outbound host called: {req.url}")

    runtime, headers = _make_runtime_with_transport(tmp_path, _handler)
    try:
        with TestClient(runtime.app) as client:
            # Enable opt-in online discovery + YouTube API
            upd = client.put(
                "/v1/settings",
                headers=headers,
                json={
                    "updates": {
                        "privacy.online_discovery_enabled": True,
                        "discovery.youtube_api_enabled": True,
                    }
                },
            )
            assert upd.status_code == 200

            imp = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(sample_media_dir / "sample_av.mp4"), "role": "query"},
            )
            video_id = imp.json()["data"]["video"]["id"]

            # 1. YouTube oEmbed + 1-unit videos.list enrichment
            yt_resp = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers={**headers, "X-KakapoVG-YouTube-Key": "test_yt_key_secret_9876"},
                json={"url": "https://youtu.be/dQw4w9WgXcQ", "fetch_metadata": True},
            )
            assert yt_resp.status_code == 200
            yt_data = yt_resp.json()["data"]
            assert yt_data["metadata_fetched"] is True
            assert yt_data["deduplicated"] is False
            assert yt_data["candidate"]["provider"] == "youtube_oembed"
            assert yt_data["candidate"]["title"] == "Original Documentary & Aerial Footage"
            assert yt_data["candidate"]["channel_or_author"] == "Archive Studio Official"
            assert yt_data["candidate"]["published_at"] == "2023-04-12T10:30:00Z"
            assert "iframe" not in json.dumps(yt_data)

            # 2. Re-attaching the same canonical URL deduplicates cleanly
            yt_dup = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={
                    "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    "fetch_metadata": False,
                    "evidence_notes": "Confirmed intro match",
                },
            )
            assert yt_dup.status_code == 200
            assert yt_dup.json()["data"]["deduplicated"] is True
            assert yt_dup.json()["data"]["candidate"]["evidence_notes"] == "Confirmed intro match"

            # 3. Vimeo oEmbed
            vm_resp = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={"url": "https://vimeo.com/76979871", "fetch_metadata": True},
            )
            assert vm_resp.status_code == 200
            assert vm_resp.json()["data"]["candidate"]["provider"] == "vimeo_oembed"
            assert vm_resp.json()["data"]["candidate"]["title"] == "Vimeo Short Film"

            # 4. Arbitrary public HTTPS URL -> ZERO scraping (saved as manual_url)
            before_count = len(seen_requests)
            other_resp = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={
                    "url": "https://example.org/public-archive/clip-1",
                    "fetch_metadata": True,
                    "title": "Archive Press Clip",
                },
            )
            assert other_resp.status_code == 200
            assert len(seen_requests) == before_count  # Strictly zero scraping requests!
            assert other_resp.json()["data"]["metadata_fetched"] is False
            assert other_resp.json()["data"]["candidate"]["provider"] == "manual_url"
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()


def test_youtube_search_header_auth_errors_and_audit_safety(
    tmp_path: Path, sample_media_dir: Path
) -> None:
    secret_key = "AIzaSyMockSecretShouldNeverLeak999"
    mode = {"behavior": "ok"}

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "www.googleapis.com"
        assert req.url.path == "/youtube/v3/search"
        assert "key=" not in str(req.url)
        assert req.headers.get("x-goog-api-key") == secret_key

        if mode["behavior"] == "quota":
            return httpx.Response(
                403,
                json={"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}},
            )
        if mode["behavior"] == "invalid_key":
            return httpx.Response(
                400,
                json={"error": {"code": 400, "details": [{"reason": "API_KEY_INVALID"}]}},
            )
        if mode["behavior"] == "offline":
            raise httpx.ConnectError("Network unreachable")

        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": {"videoId": "abc123XYZ_0"},
                        "snippet": {
                            "title": "City Skyline Drone &amp; Sunset",
                            "channelTitle": "Skyline Films",
                            "publishedAt": "2024-05-01T08:00:00Z",
                            "description": "4K licensed drone footage.",
                        },
                    }
                ]
            },
        )

    runtime, headers = _make_runtime_with_transport(tmp_path, _handler)
    try:
        with TestClient(runtime.app) as client:
            client.put(
                "/v1/settings",
                headers=headers,
                json={
                    "updates": {
                        "privacy.online_discovery_enabled": True,
                        "discovery.youtube_api_enabled": True,
                    }
                },
            )
            imp = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(sample_media_dir / "sample_av.mp4"), "role": "query"},
            )
            video_id = imp.json()["data"]["video"]["id"]

            # Missing header -> 400 API_KEY_NOT_CONFIGURED
            no_key = client.post(
                "/v1/discovery/youtube/search",
                headers=headers,
                json={"video_id": video_id, "query": "city skyline"},
            )
            assert no_key.status_code == 400
            assert no_key.json()["error"]["code"] == "API_KEY_NOT_CONFIGURED"

            # Success search
            ok_resp = client.post(
                "/v1/discovery/youtube/search",
                headers={**headers, "X-KakapoVG-YouTube-Key": secret_key},
                json={"video_id": video_id, "query": "city skyline", "max_results": 5},
            )
            assert ok_resp.status_code == 200
            ok_data = ok_resp.json()["data"]
            assert ok_data["quota_units_estimated"] == 100
            assert len(ok_data["items"]) == 1
            hit = ok_data["items"][0]
            assert hit["source_url"] == "https://www.youtube.com/watch?v=abc123XYZ_0"
            assert hit["title"] == "City Skyline Drone & Sunset"
            assert hit["already_saved"] is False

            # Save hit as persisted source candidate
            saved = client.post(
                f"/v1/videos/{video_id}/source-candidates",
                headers=headers,
                json={
                    "scan_job_id": ok_data["scan_job_id"],
                    "provider": hit["provider"],
                    "source_url": hit["source_url"],
                    "title": hit["title"],
                    "channel_or_author": hit["channel_or_author"],
                    "published_at": hit["published_at"],
                },
            )
            assert saved.status_code == 200

            # Quota exceeded error mapping + non-retryable audit job
            mode["behavior"] = "quota"
            q_resp = client.post(
                "/v1/discovery/youtube/search",
                headers={**headers, "X-KakapoVG-YouTube-Key": secret_key},
                json={"video_id": video_id, "query": "quota test"},
            )
            assert q_resp.status_code == 429
            assert q_resp.json()["error"]["code"] == "YOUTUBE_QUOTA_EXCEEDED"
            assert secret_key not in q_resp.text

            # Invalid API key mapping
            mode["behavior"] = "invalid_key"
            inv_resp = client.post(
                "/v1/discovery/youtube/search",
                headers={**headers, "X-KakapoVG-YouTube-Key": secret_key},
                json={"video_id": video_id, "query": "invalid key test"},
            )
            assert inv_resp.status_code == 401
            assert inv_resp.json()["error"]["code"] == "YOUTUBE_INVALID_API_KEY"

            # Offline network failure mapping
            mode["behavior"] = "offline"
            off_resp = client.post(
                "/v1/discovery/youtube/search",
                headers={**headers, "X-KakapoVG-YouTube-Key": secret_key},
                json={"video_id": video_id, "query": "offline test"},
            )
            assert off_resp.status_code == 503
            assert off_resp.json()["error"]["code"] == "NETWORK_UNAVAILABLE"

            # Verify zero secret leakage in SQLite scan_jobs & online discovery jobs reject retry
            with runtime.session_factory() as session:
                jobs = list(session.scalars(select(ScanJob)).all())
                failed_disc_job_id: str | None = None
                for job in jobs:
                    assert secret_key not in (job.config_json or "")
                    assert secret_key not in (job.error_message or "")
                    cfg = json.loads(job.config_json or "{}")
                    if cfg.get("task") == "online_discovery" and job.status == "FAILED":
                        failed_disc_job_id = job.id
                assert failed_disc_job_id is not None

            retry_resp = client.post(f"/v1/jobs/{failed_disc_job_id}/retry", headers=headers)
            assert retry_resp.status_code == 409
            assert retry_resp.json()["error"]["code"] == "JOB_NOT_RETRYABLE"
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()


def test_acoustid_lookup_chromaprint_caching_and_errors(tmp_path: Path) -> None:
    if not shutil.which("fpcalc"):
        pytest.skip("fpcalc binary required for AcoustID Chromaprint encoding test")

    clip_path = generate_test_video(
        tmp_path / "music_sample.mp4",
        duration=4.5,
        width=160,
        height=90,
        include_audio=True,
    )

    secret_key = "acoustid_secret_key_555"
    seen_forms: list[dict[str, list[str]]] = []
    mode = {"behavior": "ok"}

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.acoustid.org"
        assert req.url.path == "/v2/lookup"
        form = parse_qs(req.content.decode("utf-8"))
        seen_forms.append(form)
        assert form["client"] == [secret_key]
        assert len(form["fingerprint"][0]) > 16

        if mode["behavior"] == "rate_limit":
            return httpx.Response(429, json={"status": "error", "error": {"code": 14}})
        if mode["behavior"] == "bad_key":
            return httpx.Response(200, json={"status": "error", "error": {"code": 4}})

        return httpx.Response(
            200,
            json={
                "status": "ok",
                "results": [
                    {
                        "id": "2b226958-8250-4d56-9a25-3b964340798e",
                        "score": 0.94,
                        "recordings": [
                            {
                                "id": "f277189f-86f2-4e8b-9679-b1d31fa8efd2",
                                "title": "Licensed Synth Suite",
                                "artists": [{"name": "Test Composer"}],
                            }
                        ],
                    }
                ],
            },
        )

    runtime, headers = _make_runtime_with_transport(tmp_path, _handler)
    try:
        with TestClient(runtime.app) as client:
            client.put(
                "/v1/settings",
                headers=headers,
                json={
                    "updates": {
                        "privacy.online_discovery_enabled": True,
                        "discovery.acoustid_enabled": True,
                    }
                },
            )
            imp = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(clip_path), "role": "query"},
            )
            video_id = imp.json()["data"]["video"]["id"]

            # Run local audio analysis first so AudioFingerprint row exists for caching
            aud_job = client.post(
                f"/v1/videos/{video_id}/analyze-audio",
                headers=headers,
                json={"force": True},
            )
            assert aud_job.status_code == 200
            _wait_for_job(client, headers, aud_job.json()["data"]["id"])

            # 1st AcoustID lookup generates & caches encoded_fingerprint
            res1 = client.post(
                "/v1/discovery/acoustid/lookup",
                headers={**headers, "X-KakapoVG-AcoustID-Key": secret_key},
                json={"video_id": video_id, "min_score": 0.5},
            )
            assert res1.status_code == 200
            d1 = res1.json()["data"]
            assert len(d1["items"]) == 1
            assert d1["items"][0]["provider"] == "acoustid"
            assert (
                d1["items"][0]["source_url"]
                == "https://musicbrainz.org/recording/f277189f-86f2-4e8b-9679-b1d31fa8efd2"
            )
            assert d1["items"][0]["title"] == "Licensed Synth Suite"
            assert d1["items"][0]["channel_or_author"] == "Test Composer"
            assert d1["items"][0]["score"] == pytest.approx(0.94)

            with runtime.session_factory() as session:
                fp_row = session.scalar(select(AudioFingerprint).limit(1))
                assert fp_row is not None
                assert fp_row.encoded_fingerprint is not None
                assert len(fp_row.encoded_fingerprint) > 16

            # Error mappings (429 rate limit & code 4 bad key)
            mode["behavior"] = "rate_limit"
            r_429 = client.post(
                "/v1/discovery/acoustid/lookup",
                headers={**headers, "X-KakapoVG-AcoustID-Key": secret_key},
                json={"video_id": video_id},
            )
            assert r_429.status_code == 429
            assert r_429.json()["error"]["code"] == "PROVIDER_RATE_LIMITED"

            mode["behavior"] = "bad_key"
            r_bad = client.post(
                "/v1/discovery/acoustid/lookup",
                headers={**headers, "X-KakapoVG-AcoustID-Key": secret_key},
                json={"video_id": video_id},
            )
            assert r_bad.status_code == 401
            assert r_bad.json()["error"]["code"] == "ACOUSTID_INVALID_API_KEY"
            assert secret_key not in r_bad.text
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()

    # Verify graceful error when fpcalc is unavailable
    rt_no_fp, h_no_fp = _make_runtime_with_transport(
        tmp_path / "no_fp",
        lambda _req: httpx.Response(200, json={"status": "ok", "results": []}),
        fpcalc_bin="/nonexistent/fpcalc-missing",
    )
    try:
        with TestClient(rt_no_fp.app) as client:
            client.put(
                "/v1/settings",
                headers=h_no_fp,
                json={
                    "updates": {
                        "privacy.online_discovery_enabled": True,
                        "discovery.acoustid_enabled": True,
                    }
                },
            )
            imp = client.post(
                "/v1/videos/import",
                headers=h_no_fp,
                json={"source_path": str(clip_path), "role": "query"},
            )
            vid = imp.json()["data"]["video"]["id"]
            r_missing = client.post(
                "/v1/discovery/acoustid/lookup",
                headers={**h_no_fp, "X-KakapoVG-AcoustID-Key": secret_key},
                json={"video_id": vid},
            )
            assert r_missing.status_code == 422
            assert r_missing.json()["error"]["code"] == "FPCALC_REQUIRED_FOR_ACOUSTID"
    finally:
        rt_no_fp.job_worker.shutdown(wait=True)
        rt_no_fp.db_engine.dispose()


def test_source_candidate_verification_and_m8_report_integration(
    tmp_path: Path, sample_media_dir: Path
) -> None:
    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "www.youtube.com" and req.url.path == "/oembed":
            return httpx.Response(
                200,
                json={"title": "Verified Source Footage", "author_name": "Original Creator"},
            )
        return httpx.Response(404, json={})

    runtime, headers = _make_runtime_with_transport(tmp_path, _handler)
    try:
        with TestClient(runtime.app) as client:
            client.put(
                "/v1/settings",
                headers=headers,
                json={"updates": {"privacy.online_discovery_enabled": True}},
            )
            imp = client.post(
                "/v1/videos/import",
                headers=headers,
                json={"source_path": str(sample_media_dir / "sample_av.mp4"), "role": "query"},
            )
            video_id = imp.json()["data"]["video"]["id"]

            # Inspect YouTube reference URL via oEmbed
            insp = client.post(
                f"/v1/videos/{video_id}/source-candidates/url",
                headers=headers,
                json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "fetch_metadata": True},
            )
            assert insp.status_code == 200
            cand_id = insp.json()["data"]["candidate"]["id"]

            # Confirm candidate + add reviewer evidence note
            patch = client.patch(
                f"/v1/source-candidates/{cand_id}",
                headers=headers,
                json={
                    "verification_status": "user_confirmed",
                    "evidence_notes": "Confirmed matching studio upload date prior to draft.",
                },
            )
            assert patch.status_code == 200
            assert patch.json()["data"]["verification_status"] == "user_confirmed"

            # Verify video DTO reflects source_candidate_count == 1
            v_get = client.get(f"/v1/videos/{video_id}", headers=headers)
            assert v_get.json()["data"]["source_candidate_count"] == 1

            # Generate M8 investigation report (with PDF)
            rep_job = client.post(
                f"/v1/videos/{video_id}/reports",
                headers=headers,
                json={"include_pdf": True, "licensing_verified": False},
            )
            assert rep_job.status_code == 200
            finished = _wait_for_job(client, headers, rep_job.json()["data"]["id"])
            assert finished["status"] == "COMPLETED"

            rep_list = client.get(f"/v1/reports?video_id={video_id}", headers=headers)
            assert rep_list.status_code == 200
            report = rep_list.json()["data"]["items"][0]

            # Marks local_and_online while keeping local risk separate (0 refs -> REVIEW_REQUIRED)
            assert report["scan_scope"] == "local_and_online"
            assert report["overall_risk"] == "REVIEW_REQUIRED"
            assert report["source_candidate_count"] == 1
            assert report["has_pdf"] is True

            md = report["summary_markdown"]
            assert "## 4. External Source Candidates (Optional Online Discovery)" in md
            assert "## 5. Scope, Limitations & Non-Legal Notice" in md
            assert "Verified Source Footage" in md
            assert "user_confirmed" in md
            assert "Confirmed matching studio upload date prior to draft." in md
            assert "did NOT query YouTube Content ID, Meta Rights Manager" in md

            # Verify generated PDF exists and starts with valid %PDF- header
            pdf_res = client.get(f"/v1/reports/{report['id']}/resolve-pdf", headers=headers)
            assert pdf_res.status_code == 200
            pdf_path = Path(pdf_res.json()["data"]["file_path"])
            assert pdf_path.is_file()
            assert pdf_path.read_bytes().startswith(b"%PDF-")

            # Delete candidate cleanly
            del_resp = client.delete(f"/v1/source-candidates/{cand_id}", headers=headers)
            assert del_resp.status_code == 200
            lst = client.get(f"/v1/videos/{video_id}/source-candidates", headers=headers)
            assert lst.json()["data"]["total"] == 0
    finally:
        runtime.job_worker.shutdown(wait=True)
        runtime.db_engine.dispose()
