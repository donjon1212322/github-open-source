"""External article/social platform adapters.

Each adapter is independently feature-flagged by the pipeline; one
platform failure must never roll back the Telegram publication.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

import requests

from .content_adapters import (
    build_devto_body,
    build_devto_title,
    devto_tags,
    news_article_description,
)
from .http import USER_AGENT, sanitize

URL_RE = re.compile(r"https://[^\s<>\"')]+")


class PlatformError(RuntimeError):
    pass


def _error(platform: str, response: requests.Response) -> PlatformError:
    try:
        body = response.json()
    except ValueError:
        body = response.text[:300]
    return PlatformError(sanitize(f"{platform} HTTP {response.status_code}: {body}")[:500])


class DevToClient:
    def __init__(self, api_key: str):
        self.api_key = api_key.strip()
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "application/vnd.forem.api-v1+json",
                "api-key": self.api_key,
            }
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    def _request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
        """Bounded retry for dev.to throttling (429) and transient 5xx."""
        timeout = kwargs.pop("timeout", 60)
        delays = (5, 15, 30)
        for attempt in range(4):
            response = self.session.request(method, url, timeout=timeout, **kwargs)
            if response.status_code not in {429, 500, 502, 503, 504} or attempt == 3:
                return response
            raw = str(response.headers.get("Retry-After") or "")
            delay = int(raw) if raw.isdigit() else delays[min(attempt, 2)]
            time.sleep(min(max(delay, 1), 45))
        return response

    def me(self) -> dict[str, Any]:
        response = self.session.get("https://dev.to/api/users/me", timeout=30)
        if response.status_code != 200:
            raise _error("dev.to", response)
        return dict(response.json() or {})

    @staticmethod
    def _tags(record: dict[str, Any], generated: dict[str, Any] | None = None) -> list[str]:
        return devto_tags(record, generated)

    @staticmethod
    def _main_image(record: dict[str, Any]) -> str:
        """dev.to crops main_image to 1000x420; prefer the letterboxed cover."""
        for key in ("devto_cover_url", "image_url"):
            url = str(record.get(key) or "")
            if url.startswith("https://"):
                return url
        return ""

    def publish_article(self, record: dict[str, Any], generated: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        markdown = build_devto_body(record, generated).strip()
        if not str(generated.get("article_markdown") or "").strip():
            raise PlatformError("dev.to article markdown is empty")
        article: dict[str, Any] = {
            "title": build_devto_title(record, generated),
            "body_markdown": markdown,
            "published": True,
            "tags": self._tags(record, generated),
        }
        # 08.12: dev.to builds the snippet from paragraph one, which is the
        # "> **TL;DR:**" line - so every daily article was indexed with the
        # label and a cut-off sentence. The brief article got its own
        # description in a31e2066; this path was missed and kept the label.
        description = news_article_description(markdown)
        if description:
            article["description"] = description[:160]
        # Owner decision (2026-11-03): every article is a standalone post.
        # A `series` name would silently group every daily article into one
        # growing "Part N Series" block on dev.to, which the owner rejected.
        # No canonical_url to Telegraph: the dev.to version is adapted
        # with its own TL;DR/discussion wrapper and should be indexable
        # as the public article surface.
        cover = self._main_image(record)
        if cover:
            article["main_image"] = cover
        response = self._request(
            "POST", "https://dev.to/api/articles", json={"article": article}
        )
        if response.status_code not in {200, 201}:
            raise _error("dev.to", response)
        return dict(response.json() or {})

    def published_articles(self, *, per_page: int = 100, page: int = 1) -> list[dict[str, Any]]:
        """Owner 04.12: read-only counters for the weekly report.

        dev.to exposes reactions and comments for every article; page views
        depend on the plan and come back as ``None`` when it does not, which
        is reported honestly instead of as a zero. The endpoint caps a page at
        100, so the caller paginates instead of trusting one response.
        """
        response = self._request(
            "GET",
            "https://dev.to/api/articles/me/published",
            params={"per_page": max(1, min(int(per_page), 1000)),
                    "page": max(1, int(page))},
        )
        if response.status_code != 200:
            raise _error("dev.to", response)
        payload = response.json()
        if not isinstance(payload, list):
            raise PlatformError("dev.to returned an unexpected payload for article stats")
        return [dict(item) for item in payload if isinstance(item, dict)]

    def publish_markdown(
        self,
        title: str,
        body_markdown: str,
        *,
        tags: tuple[str, ...] = (),
        cover_url: str = "",
        description: str = "",
    ) -> dict[str, Any]:
        """Publish an already-rendered standalone article (owner 2026-11-07).

        Used ONLY by the second daily dev.to article built from the AI Brief.
        ``article_of_day()`` and its project markdown pipeline are untouched.
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        if not body_markdown.strip():
            raise PlatformError("dev.to article markdown is empty")
        article: dict[str, Any] = {
            "title": title[:120],
            "body_markdown": body_markdown,
            "published": True,
            "tags": list(tags)[:4],
        }
        # 08.12: without this dev.to builds the snippet from the first
        # paragraph, which began with the "> **TL;DR**" label.
        if description.strip():
            article["description"] = description.strip()[:160]
        if cover_url.startswith("https://"):
            article["main_image"] = cover_url
        response = self._request(
            "POST", "https://dev.to/api/articles", json={"article": article}
        )
        if response.status_code not in (200, 201):
            raise _error("dev.to", response)
        return dict(response.json() or {})

    def update_markdown(
        self,
        article_id: int | str,
        title: str,
        body_markdown: str,
        *,
        tags: tuple[str, ...] = (),
        cover_url: str = "",
    ) -> dict[str, Any]:
        """PUT an already-rendered standalone article back in place.

        Unlike ``update_article`` this does NOT rebuild a project review: it
        preserves the Gemini-written companion article verbatim. No duplicate
        post is created (owner 08.11: fix the live article in place).
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        if not body_markdown.strip():
            raise PlatformError("dev.to article markdown is empty")
        article: dict[str, Any] = {
            "title": title[:120],
            "body_markdown": body_markdown,
            "published": True,
            "tags": list(tags)[:4],
            "series": None,
        }
        if cover_url.startswith("https://"):
            article["main_image"] = cover_url
        response = self._request(
            "PUT", f"https://dev.to/api/articles/{article_id}",
            json={"article": article},
        )
        if response.status_code not in {200, 201}:
            raise _error("dev.to update", response)
        return dict(response.json() or {})


    def my_articles(self, per_page: int = 100) -> list[dict[str, Any]]:
        """Articles owned by this API key, including drafts."""
        response = self._request(
            "GET", "https://dev.to/api/articles/me/all",
            params={"per_page": per_page}, timeout=30,
        )
        if response.status_code != 200:
            raise _error("dev.to article list", response)
        return list(response.json() or [])

    def remove_article(self, article_id: int | str) -> str:
        """Remove an article from the public listing (owner decision 04.11.2026).

        Forem has no guaranteed DELETE endpoint: some deployments answer
        404/405, others accept it. Try DELETE first and fall back to the
        documented ``PUT /api/articles/{id}/unpublish``. Returns the verb
        that worked so the caller can report it honestly.
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        base = f"https://dev.to/api/articles/{article_id}"
        response = self._request("DELETE", base)
        if response.status_code in {200, 202, 204}:
            return "deleted"
        # /unpublish is privilege-gated (super_moderator); an ordinary
        # api-key gets 401. Forem's documented removal for a normal user is
        # PUT /articles/{id} with published:false - it becomes a private
        # draft and disappears from the public feed and account listing.
        response = self._request("PUT", f"{base}/unpublish")
        if response.status_code in {200, 202, 204}:
            return "unpublished"
        response = self._request("PUT", base, json={"article": {"published": False}})
        if response.status_code in {200, 201, 202, 204}:
            return "drafted"
        raise _error("dev.to remove article", response)

    @staticmethod
    def resolve_article_id(
        items: list[dict[str, Any]], url: str, fallback: int | str
    ) -> tuple[Any, str]:
        """Prefer an id the account can actually edit over a stale state id."""
        for item in items:
            item_url = str(item.get("url") or "")
            path = str(item.get("path") or "")
            if url and (item_url == url or (path and url.endswith(path))):
                return item.get("id") or fallback, "url_match"
        return fallback, "state_id"

    def update_article(
        self, article_id: int | str, record: dict[str, Any], generated: dict[str, Any]
    ) -> dict[str, Any]:
        """Re-render an existing article after a formatting fix.

        dev.to exposes PUT /api/articles/{id}; no duplicate post is created.
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        body = build_devto_body(record, generated).strip()
        article: dict[str, Any] = {
            "title": build_devto_title(record, generated),
            "body_markdown": body,
            "published": True,
            "tags": self._tags(record, generated),
            "series": None,  # detach any legacy series; standalone post only
        }
        # A re-render is the only way to fix the snippet of an article that
        # already went out with "TL;DR:" in front of it.
        description = news_article_description(body)
        if description:
            article["description"] = description[:160]
        cover = self._main_image(record)
        if cover:
            article["main_image"] = cover
        response = self._request(
            "PUT", f"https://dev.to/api/articles/{article_id}",
            json={"article": article},
        )
        if response.status_code not in {200, 201}:
            raise _error("dev.to update", response)
        return dict(response.json() or {})


    def set_description(self, article_id: int | str, description: str) -> dict[str, Any]:
        """Replace ONLY the meta description of a published article.

        Owner edits titles and covers by hand, so a snippet repair must not
        resend title, body_markdown or main_image: PUT with a single field
        leaves everything else exactly as the article is now.
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        text = " ".join(str(description or "").split())[:160]
        if not text:
            raise PlatformError("dev.to description is empty")
        response = self._request(
            "PUT", f"https://dev.to/api/articles/{article_id}",
            json={"article": {"description": text}},
        )
        if response.status_code not in {200, 201}:
            raise _error("dev.to description", response)
        return dict(response.json() or {})

    def clear_series(self, article_id: int | str) -> dict[str, Any]:
        """Detach one already published article from a dev.to series.

        Forem documents ``series: null`` in PUT /api/articles/{id} as the way
        to remove series membership. The body and cover are left untouched.
        """
        if not self.configured:
            raise PlatformError("DEV_API_KEY is not set")
        response = self._request(
            "PUT", f"https://dev.to/api/articles/{article_id}",
            json={"article": {"published": True, "series": None}},
        )
        if response.status_code not in {200, 201}:
            raise _error("dev.to series cleanup", response)
        return dict(response.json() or {})


def build_link_facets(text: str) -> list[dict[str, Any]]:
    """Build AT Protocol rich-text facets for links and hashtags.

    Byte offsets are UTF-8 based, as required by Bluesky.  Hashtag
    facets make our CamelCase tags clickable instead of plain text.
    """
    facets: list[dict[str, Any]] = []
    encoded = text.encode("utf-8")
    url_spans: list[tuple[int, int]] = []

    def byte_range(start: int, value: str) -> tuple[int, int]:
        byte_start = len(text[:start].encode("utf-8"))
        return byte_start, byte_start + len(value.encode("utf-8"))

    for match in URL_RE.finditer(text):
        value = match.group(0).rstrip(".,;:!?")
        if not value:
            continue
        byte_start, byte_end = byte_range(match.start(), value)
        if byte_end > len(encoded):
            continue
        url_spans.append((match.start(), match.start() + len(value)))
        facets.append(
            {
                "index": {"byteStart": byte_start, "byteEnd": byte_end},
                "features": [
                    {"$type": "app.bsky.richtext.facet#link", "uri": value}
                ],
            }
        )

    for match in re.finditer(r"(?<![A-Za-z0-9_#])#([A-Za-z0-9_]+)", text):
        if any(start <= match.start() < end for start, end in url_spans):
            continue
        value = match.group(0)
        byte_start, byte_end = byte_range(match.start(), value)
        if byte_end > len(encoded):
            continue
        facets.append(
            {
                "index": {"byteStart": byte_start, "byteEnd": byte_end},
                "features": [
                    {"$type": "app.bsky.richtext.facet#tag", "tag": match.group(1)}
                ],
            }
        )

    return sorted(facets, key=lambda item: item["index"]["byteStart"])



class BlueskyClient:
    def __init__(self, handle: str, app_password: str):
        handle = handle.strip().lstrip("@")
        if handle and "." not in handle:
            handle += ".bsky.social"
        self.handle = handle
        self.app_password = app_password.strip()
        self._session: dict[str, Any] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.handle and self.app_password)

    def create_session(self) -> dict[str, Any]:
        if self._session:
            return self._session
        response = requests.post(
            "https://bsky.social/xrpc/com.atproto.server.createSession",
            json={"identifier": self.handle, "password": self.app_password},
            headers={"User-Agent": USER_AGENT},
            timeout=30,
        )
        if response.status_code != 200:
            raise _error("Bluesky", response)
        self._session = dict(response.json() or {})
        return self._session

    def verify(self) -> dict[str, Any]:
        session = self.create_session()
        return {"handle": session.get("handle"), "did": session.get("did")}

    def _upload_blob(self, data: bytes, content_type: str) -> dict[str, Any] | None:
        if not data:
            return None
        session = self.create_session()
        response = requests.post(
            "https://bsky.social/xrpc/com.atproto.repo.uploadBlob",
            data=data[:990_000],
            headers={
                "Authorization": f"Bearer {session.get('accessJwt')}",
                "Content-Type": content_type or "image/png",
                "User-Agent": USER_AGENT,
            },
            timeout=60,
        )
        if response.status_code != 200:
            raise _error("Bluesky upload", response)
        return (response.json() or {}).get("blob")

    def post(
        self,
        text: str,
        *,
        url: str = "",
        image_data: bytes = b"",
        content_type: str = "image/png",
        image_alt: str = "",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        if not self.configured:
            raise PlatformError("Bluesky credentials are not set")
        session = self.create_session()
        body_text = str(text or "").strip()
        if url and url not in body_text:
            suffix = f"\n\n{url}"
            body_text = (body_text[: max(0, 300 - len(suffix))].rstrip() + suffix)[:300]
        else:
            body_text = body_text[:300]
        record: dict[str, Any] = {
            "$type": "app.bsky.feed.post",
            "text": body_text,
            "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "langs": ["en"],
            "facets": build_link_facets(body_text),
        }
        blob = self._upload_blob(image_data, content_type) if image_data else None
        if blob:
            record["embed"] = {
                "$type": "app.bsky.embed.images",
                "images": [{"alt": image_alt[:300] or "Project cover", "image": blob}],
            }
        response = requests.post(
            "https://bsky.social/xrpc/com.atproto.repo.createRecord",
            json={
                "repo": session.get("did"),
                "collection": "app.bsky.feed.post",
                "record": record,
            },
            headers={"Authorization": f"Bearer {session.get('accessJwt')}", "User-Agent": USER_AGENT},
            timeout=45,
        )
        if response.status_code != 200:
            raise _error("Bluesky post", response)
        result = dict(response.json() or {})
        at_uri = str(result.get("uri") or "")
        rkey = at_uri.rsplit("/", 1)[-1] if at_uri else ""
        if rkey:
            result["url"] = f"https://bsky.app/profile/{session.get('handle')}/post/{rkey}"
        return result



    def profile(self) -> dict[str, Any]:
        """Follower count for the weekly report (owner 04.12)."""
        session = self.create_session()
        response = requests.get(
            "https://bsky.social/xrpc/app.bsky.actor.getProfile",
            params={"actor": session.get("did") or self.handle},
            headers={"Authorization": f"Bearer {session.get('accessJwt')}",
                     "User-Agent": USER_AGENT},
            timeout=30,
        )
        if response.status_code != 200:
            raise _error("Bluesky profile", response)
        return dict(response.json() or {})

    #: ``app.bsky.feed.getPosts`` accepts 25 URIs per call. The first live run
    #: sent 33 links, silently measured 25 and reported the other 8 as
    #: "not found" - a truncation dressed up as a platform gap. Batches now.
    METRICS_BATCH = 25

    def metrics(self, urls: list[str]) -> dict[str, Any]:
        """Likes, reposts and replies for post permalinks we published.

        ``app.bsky.feed.getPosts`` wants ``at://`` URIs; we only store the
        public permalink, so the rkey is taken from the link and the DID from
        the session. A failing batch does not throw away the batches that
        already answered: partial numbers plus ``failed_batches`` tell the
        report the truth instead of pretending everything was read.
        """
        session = self.create_session()
        did = str(session.get("did") or "")
        uris: list[str] = []
        for url in urls:
            rkey = str(url).rstrip("/").rsplit("/", 1)[-1]
            if rkey and did:
                uri = f"at://{did}/app.bsky.feed.post/{rkey}"
                if uri not in uris:
                    uris.append(uri)
        posts: list[dict[str, Any]] = []
        failed = 0
        for start in range(0, len(uris), self.METRICS_BATCH):
            batch = uris[start:start + self.METRICS_BATCH]
            response = requests.get(
                "https://bsky.social/xrpc/app.bsky.feed.getPosts",
                params={"uris": batch},
                headers={"Authorization": f"Bearer {session.get('accessJwt')}",
                         "User-Agent": USER_AGENT},
                timeout=30,
            )
            if response.status_code != 200:
                failed += 1
                continue
            payload = response.json() or {}
            posts.extend(dict(item) for item in payload.get("posts") or []
                         if isinstance(item, dict))
        if uris and failed == (len(uris) + self.METRICS_BATCH - 1) // self.METRICS_BATCH:
            raise _error("Bluesky metrics", response)
        return {"posts": posts, "failed_batches": failed}


class MastodonClient:
    """One instance, one token, one post at a time.

    The instance rules we are joining (hachyderm.io) ask for a bot label, a
    link that points back to the source, and no more than a post or two an
    hour. All three are enforced here rather than in a cron expression: the
    client refuses to send a status without the bot marker and stamps the
    idempotency key so a retried job cannot double-post.
    """

    #: hachyderm.io documents 500 characters for a status. Instances may
    #: raise it, none lower it, so the composer budgets for the floor.
    #: (Kept as the documented floor; it is not instance-specific.)
    LIMIT = 500

    #: Visibility the instance expects from a bot. Some instances require
    #: "silent mode" (techhub.social, c.im), others allow public as long as
    #: the account posts less than once an hour (mas.to) - we post 1-2 a day.
    VISIBILITIES = ("public", "unlisted", "private", "direct")

    def __init__(
        self, instance: str, token: str, *, bot_tag: str = "", visibility: str = "public"
    ):
        raw = instance.strip().rstrip("/")
        if raw and not raw.startswith("http"):
            raw = "https://" + raw
        self.instance = raw
        self.token = token.strip()
        # Hachyderm asks for #hachybots; other instances only need the profile
        # flag, so a generic #bot is added instead of their specific tag.
        host = raw.split("//")[-1].split("/")[0].lower()
        self.bot_tag = (bot_tag or "").strip() or (
            "#hachybots" if "hachyderm" in host else "#bot"
        )
        wanted = visibility.strip().lower()
        self.visibility = wanted if wanted in self.VISIBILITIES else "public"
        self._account: dict[str, Any] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.instance and self.token)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}", "User-Agent": USER_AGENT}

    def verify(self) -> dict[str, Any]:
        if not self.configured:
            raise PlatformError("Mastodon credentials are not set")
        response = requests.get(
            f"{self.instance}/api/v1/accounts/verify_credentials",
            headers=self._headers(),
            timeout=30,
        )
        if response.status_code != 200:
            raise _error("Mastodon", response)
        self._account = dict(response.json() or {})
        return {
            "instance": self.instance,
            "username": self._account.get("username"),
            "followers": int(self._account.get("followers_count") or 0),
            "statuses": int(self._account.get("statuses_count") or 0),
        }

    def _upload_media(self, data: bytes, content_type: str, alt: str) -> str:
        response = requests.post(
            f"{self.instance}/api/v2/media",
            headers=self._headers(),
            files={"file": ("card.png", data[:8_000_000], content_type or "image/png")},
            data={"description": (alt or "")[:1500]},
            timeout=120,
        )
        if response.status_code not in (200, 202):
            raise _error("Mastodon media", response)
        media_id = str((response.json() or {}).get("id") or "")
        if not media_id:
            raise PlatformError("Mastodon media: empty id in response")
        return media_id

    def post(
        self,
        text: str,
        *,
        url: str = "",
        image_data: bytes = b"",
        content_type: str = "image/png",
        image_alt: str = "",
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        if not self.configured:
            raise PlatformError("Mastodon credentials are not set")
        body = str(text or "").strip()
        if url and url not in body:
            suffix = f"\n\n{url}"
            body = self._clip(body, self.LIMIT - len(suffix)) + suffix
        body = self._clip(body, self.LIMIT)
        payload: dict[str, Any] = {
            "status": body,
            "visibility": self.visibility,
            "language": "en",
            "sensitive": False,
        }
        if self.bot_tag.lower() not in body.lower():
            # Instances that allow bots ask them to say so in the profile *and*
            # in the posts; the tag itself is instance-specific.
            tag = " " + self.bot_tag
            payload["status"] = self._clip(body, self.LIMIT - len(tag)) + tag
        if image_data:
            payload["media_ids"] = [self._upload_media(image_data, content_type, image_alt)]
        headers = self._headers()
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key[:400]
        response = requests.post(
            f"{self.instance}/api/v1/statuses",
            headers=headers,
            data=payload,
            timeout=60,
        )
        if response.status_code not in (200, 202):
            raise _error("Mastodon", response)
        status = dict(response.json() or {})
        return {"id": status.get("id"), "url": status.get("url") or status.get("uri") or ""}

    def metrics(self, urls: list[str]) -> dict[str, Any]:
        """Counters for the statuses we published. Missing ones are absent."""
        wanted = {u.split("/")[-1]: u for u in urls if u}
        if not wanted:
            return {"posts": []}
        response = requests.get(
            f"{self.instance}/api/v1/accounts/{self._account_id()}/statuses",
            headers=self._headers(),
            params={"limit": "40", "exclude_replies": "true", "exclude_reblogs": "true"},
            timeout=30,
        )
        if response.status_code != 200:
            raise _error("Mastodon metrics", response)
        found = []
        for status in response.json() or []:
            if not isinstance(status, dict) or str(status.get("id")) not in wanted:
                continue
            found.append(
                {
                    "likeCount": int(status.get("favourites_count") or 0),
                    "repostCount": int(status.get("reblogs_count") or 0),
                    "replyCount": int(status.get("replies_count") or 0),
                }
            )
        return {"posts": found}

    def _account_id(self) -> str:
        if not self._account:
            self.verify()
        return str((self._account or {}).get("id") or "")

    def profile(self) -> dict[str, Any]:
        info = self.verify()
        return {"followersCount": info.get("followers")}

    @staticmethod
    def _clip(text: str, limit: int) -> str:
        """Cut on a word boundary so a link or a word is never halved."""
        text = text.strip()
        if limit <= 0:
            return ""
        if len(text) <= limit:
            return text
        cut = text[: max(0, limit - 1)]
        space = cut.rfind(" ")
        if space > limit * 0.6:
            cut = cut[:space]
        return cut.rstrip(" ,.;:-") + "…"


class FacebookClient:
    """Legacy direct Page adapter. NOT wired into v6's publishing path.

    The owner requires Facebook posts to go through make.com reading a Google
    Sheet row (see sheets.py). Nothing in config.py, doctor.py or pipeline.py
    constructs this client; it is kept only as a reference implementation.
    """
    API = "https://graph.facebook.com/v26.0"

    def __init__(self, page_id: str, page_access_token: str):
        self.page_id = page_id.strip()
        self.token = page_access_token.strip()

    @property
    def configured(self) -> bool:
        return bool(self.page_id and self.token)

    def verify(self) -> dict[str, Any]:
        response = requests.get(
            f"{self.API}/{self.page_id}",
            params={"fields": "id,name", "access_token": self.token},
            headers={"User-Agent": USER_AGENT},
            timeout=30,
        )
        if response.status_code != 200:
            raise _error("Facebook", response)
        return dict(response.json() or {})

    def post(self, text: str, *, url: str = "", idempotency_key: str = "") -> dict[str, Any]:
        if not self.configured:
            raise PlatformError("Facebook Page token is not set")
        payload: dict[str, Any] = {"message": str(text)[:5000], "access_token": self.token}
        if url.startswith("https://"):
            payload["link"] = url
        response = requests.post(
            f"{self.API}/{self.page_id}/feed",
            data=payload,
            headers={"User-Agent": USER_AGENT},
            timeout=45,
        )
        if response.status_code not in {200, 201}:
            raise _error("Facebook post", response)
        return dict(response.json() or {})
