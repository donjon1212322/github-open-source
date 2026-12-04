"""Owner 04.12: "посмотри в брифе не вышло фото".

ImgBB answered HTTP 503 with an HTML "Down for maintenance" page, Telegraph's
upload answers HTTP 400 for every client, so the card could not be hosted and
the brief went out as plain text. Release assets are unusable for previews
(``application/octet-stream`` + ``content-disposition: attachment``), but
raw.githubusercontent.com serves a real ``image/png``.
"""
from __future__ import annotations

from datetime import datetime, timezone

from ghos_v6 import pipeline
from ghos_v6.media_host import MediaHostError, RawGitHubBranchMediaHost

NOW = datetime(2026, 12, 4, 5, 20, tzinfo=timezone.utc)


class _FakeGitHub:
    """Minimal Git Data API: refs, blobs, trees, commits."""

    def __init__(self, existing_ref: str = ""):
        self.existing_ref = existing_ref
        self.calls: list[tuple[str, str]] = []
        self.commits: list[dict] = []
        self.ref_sha = existing_ref

    def __call__(self, method, url, *, headers=None, json_body=None, params=None,
                 timeout=0, retries=0, retry_post=False):
        self.calls.append((method, url))
        if url.endswith("/git/ref/heads/media"):
            if self.ref_sha:
                return 200, {"object": {"sha": self.ref_sha}}, None
            return 404, {"message": "Not Found"}, None
        if "/git/commits/" in url and method == "GET":
            return 200, {"sha": self.ref_sha, "tree": {"sha": "tree-old"}}, None
        if url.endswith("/git/blobs"):
            return 201, {"sha": "blob-new"}, None
        if url.endswith("/git/trees"):
            return 201, {"sha": "tree-new"}, None
        if url.endswith("/git/commits") and method == "POST":
            self.commits.append(json_body or {})
            return 201, {"sha": "commit-new"}, None
        if method in ("PATCH", "POST") and "/git/refs" in url:
            return 200, {"object": {"sha": json_body.get("sha")}}, None
        return 500, {"message": "unexpected"}, None


def test_the_fallback_serves_a_raw_github_url_with_a_real_content_type():
    api = _FakeGitHub()
    host = RawGitHubBranchMediaHost("token", "owner/name", request_fn=api, now_fn=lambda: NOW)
    url = host.upload_image(b"png-bytes", filename="ai-brief.png")
    assert url == (
        "https://raw.githubusercontent.com/owner/name/media/"
        "cards/2026-12-04T052000-ai-brief-"
        + url.rsplit("-", 1)[-1]
    ), url
    assert url.endswith(".png")


def test_the_first_upload_creates_the_branch_and_the_next_ones_extend_it():
    api = _FakeGitHub()
    host = RawGitHubBranchMediaHost("token", "owner/name", request_fn=api, now_fn=lambda: NOW)
    host.upload_image(b"first", filename="a.png")
    assert any(method == "POST" and url.endswith("/git/refs") for method, url in api.calls)
    api.calls.clear()
    api.ref_sha = "commit-new"
    host.upload_image(b"second", filename="b.png")
    assert any(method == "PATCH" and url.endswith("/git/refs/heads/media") for method, url in api.calls)


def test_a_broken_branch_lookup_is_an_error_not_a_silent_pass():
    class _Broken(_FakeGitHub):
        def __call__(self, method, url, **kwargs):
            self.calls.append((method, url))
            return 500, {"message": "boom"}, None

    host = RawGitHubBranchMediaHost("token", "owner/name", request_fn=_Broken(), now_fn=lambda: NOW)
    try:
        host.upload_image(b"x", filename="a.png")
    except MediaHostError as exc:
        assert "HTTP 500" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("a 500 must not be treated as 'branch missing'")


def test_an_unconfigured_host_refuses_instead_of_pretending(monkeypatch):
    host = RawGitHubBranchMediaHost("", "")
    assert host.configured is False
    try:
        host.upload_image(b"x", filename="a.png")
    except MediaHostError as exc:
        assert "not configured" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("empty token must raise")


def test_the_pipeline_prefers_imgbb_then_raw_github_then_telegraph(monkeypatch):
    order: list[str] = []

    class _ImgBB:
        def __init__(self, *_a, **_k):
            pass

        configured = True

        def upload_image(self, *_a, **_k):
            order.append("imgbb")
            raise MediaHostError("HTTP 503 down for maintenance")

    class _Raw:
        def __init__(self, *_a, **_k):
            pass

        configured = True

        def upload_image(self, *_a, **_k):
            order.append("github-raw")
            return "https://raw.githubusercontent.com/o/n/media/cards/x.png"

    class _Telegraph:
        def __init__(self, *_a, **_k):
            pass

        def upload_image(self, *_a, **_k):  # pragma: no cover - must not run
            order.append("telegraph")
            return "https://telegra.ph/x.png"

    monkeypatch.setattr(pipeline, "ImgBBMediaHost", _ImgBB)
    monkeypatch.setattr(pipeline, "RawGitHubBranchMediaHost", _Raw)
    monkeypatch.setattr(pipeline, "TelegraphClient", _Telegraph)

    class _Config:
        imgbb_api_key = "key"
        GitHub_token = "token"
        GitHub_repository = "o/n"
        telegraph_access_token = "t"

        def __getattr__(self, _name):
            return ""

    url, host = pipeline._host_local_image(_Config(), b"bytes", filename="ai-brief.png")
    assert host == "github-raw" and url.startswith("https://raw.githubusercontent.com/")
    assert order == ["imgbb", "github-raw"]
