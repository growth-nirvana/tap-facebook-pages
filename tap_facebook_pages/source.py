"""What the streams read from the Graph API, once per run and Page: Page tokens, the Page, its
posts, videos and reels, and insights.

Tokens: the run gets the person's user token. Each Page's own token comes from /me/accounts, or
for a Page missing there (reached through a business portfolio) from /{page-id}?fields=access_token.
A Page whose token can't be read stops the run (ACCESS_LOST_MARKER): its tables are never written
as empty.

Meta changes what it serves. A field Meta refuses (#100 nonexisting field, #12 deprecated) is
dropped for the rest of the run and the request sent again; an insights metric Meta calls invalid
(#100 "valid insights metric") likewise. Each is logged once with NOTICE_MARKER and the stream's
other columns still load.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator
from datetime import date, datetime, timedelta, timezone
from typing import Any

from tap_facebook_pages.client import GraphClient, GraphError
from tap_facebook_pages.schemas import INSIGHT_TABLES, column_name

log = logging.getLogger("tap-facebook-pages")

ACCESS_LOST_MARKER = "FACEBOOK PAGE ACCESS LOST"
NOTICE_MARKER = "FACEBOOK PAGES NOTICE"
# Meta serves 90 days of insights per request (since/until) and keeps two years.
WINDOW_DAYS = 89
KEEP_DAYS = 730

# Meta answers some metrics under another name (Page Insights docs: post_video_ad_break_* come
# back as total_video_ad_break_*).
METRIC_ALIASES = {
    "total_video_ad_break_ad_impressions": "post_video_ad_break_ad_impressions",
    "total_video_ad_break_earnings": "post_video_ad_break_earnings",
    "total_video_ad_break_ad_cpm": "post_video_ad_break_ad_cpm",
}

# Requested fields, as Graph field-expansion trees: a name, or (name, [subfields]).
PAGE_FIELDS = [
    "id", "category", "name", "app_id", "birthday", "can_checkin", "can_post", "category_list", "checkins",
    "description", "display_subtext", "emails", "fan_count", "followers_count", "global_brand_page_name",
    "has_transitioned_to_new_page_experience", "hometown", "is_always_open", "is_community_page",
    "is_eligible_for_branded_content", "is_messenger_bot_get_started_enabled", "is_messenger_platform_bot",
    "is_owned", "is_permanently_closed", "is_published", "is_unclaimed", "phone", "place_type", "price_range",
    "promotion_eligible", "promotion_ineligible_reason", "single_line_address", "talking_about_count", "username",
    "website", "were_here_count",
]  # fmt: skip
_ATTACHMENT = ["type", "media_type", "url", "unshimmed_url", ("target", ["id", "url"]), ("media", [("image", ["src", "height", "width"]), "source"])]
POST_FIELDS = [
    "id", "updated_time", "created_time", "full_picture", "is_hidden", "is_instagram_eligible",
    "is_eligible_for_promotion", "is_expired", "is_published", "message", "parent_id", "permalink_url",
    "promotable_id", "status_type", "privacy", "shares", "message_tags", "properties",
    ("attachments", [*_ATTACHMENT, ("subattachments", _ATTACHMENT)]),
]  # fmt: skip
_VIDEO_COMMON = [
    "id", "updated_time", "ad_breaks", "backdated_time", "backdated_time_granularity", "content_category",
    "content_tags", "created_time", "custom_labels", "description", "embed_html", "embeddable", "event", "icon",
    "is_crosspost_video", "is_episode", "is_instagram_eligible", "length", "live_status", "permalink_url", "place",
    "premiere_living_room_status", "published", "scheduled_publish_time", "source", "title", "universal_video_id",
    "views", "from",
]  # fmt: skip
VIDEO_FIELDS = [
    *_VIDEO_COMMON, "format", "is_crossposting_eligible", "picture", "post_views", "privacy",
    ("thumbnails", ["id", "height", "is_preferred", "name", "scale", "uri", "width"]),
]  # fmt: skip
REEL_FIELDS = [*_VIDEO_COMMON, "status"]

_REFUSED_FIELD = re.compile(r"(?:nonexisting field \(([a-z_]+)\)|\b([a-z_]+) field is deprecated)")


def render(fields: list[Any]) -> str:
    parts = []
    for f in fields:
        if isinstance(f, tuple):
            parts.append(f"{f[0]}{{{render(f[1])}}}")
        else:
            parts.append(f)
    return ",".join(parts)


def without(fields: list[Any], name: str) -> list[Any]:
    out: list[Any] = []
    for f in fields:
        if isinstance(f, tuple):
            if f[0] != name:
                out.append((f[0], without(f[1], name)))
        elif f != name:
            out.append(f)
    return out


def day(value: str | date) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value)[:10])


def iso(value: Any) -> Any:
    """Meta's timestamps ("2026-12-02T08:00:00+0000") as ISO 8601 ("...+00:00")."""
    if isinstance(value, str) and len(value) > 5 and value[-5] in "+-" and value[-4:].isdigit():
        return f"{value[:-2]}:{value[-2:]}"
    return value


def covered_day(end_time: Any) -> str | None:
    """The day a daily value covers, at midnight UTC: Meta stamps it with the next day's start in
    the Page's time zone (end_time "2026-12-02T08:00:00+0000" is December 1)."""
    if not end_time:
        return None
    return f"{(day(end_time) - timedelta(days=1)).isoformat()}T00:00:00+00:00"


def as_json(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def notice(kind: str, **fields: Any) -> None:
    log.warning("%s %s", NOTICE_MARKER, json.dumps({"kind": kind, **fields}, sort_keys=True))


class AccessLost(RuntimeError):
    def __init__(self, page_id: str, why: str) -> None:
        self.page_id = page_id
        super().__init__(
            f"{ACCESS_LOST_MARKER} page={page_id}: {why}. The person who signed in must still manage this Facebook Page "
            "(or its business portfolio); sign in again, or stop syncing this Page."
        )


class Source:
    def __init__(self, client: GraphClient, config: dict[str, Any], initial_state: dict[str, Any], today: date | None = None) -> None:
        self.g = client
        self.config = config
        self.initial_state = initial_state or {}
        self.today = today or datetime.now(timezone.utc).date()
        raw = config.get("page_ids") or []
        self.page_ids = [p.strip() for p in raw.split(",") if p.strip()] if isinstance(raw, str) else [str(p) for p in raw]
        self._tokens: dict[str, str] | None = None
        self._posts: dict[str, list[dict[str, Any]]] = {}
        self._videos: dict[str, list[dict[str, Any]]] = {}
        self._reels: dict[str, list[dict[str, Any]]] = {}
        self.refused_fields: dict[str, set[str]] = {}
        self.refused_metrics: set[str] = set()
        self._cache: dict[tuple[Any, ...], Any] = {}

    # --- settings ----------------------------------------------------------------------------
    @property
    def start_day(self) -> date:
        return day(self.config["start_date"])

    @property
    def end_day(self) -> date:
        end = self.config.get("end_date")
        return min(day(end), self.today) if end else self.today

    @property
    def lookback_days(self) -> int:
        v = self.config.get("lookback_days")
        return 3 if v is None else int(v)

    @property
    def post_lookback_days(self) -> int:
        v = self.config.get("post_lookback_days")
        return 90 if v is None else int(v)

    @property
    def snapshot(self) -> str:
        """The date lifetime metrics are recorded under: the run's day, midnight UTC."""
        return f"{self.today.isoformat()}T00:00:00+00:00"

    # --- tokens --------------------------------------------------------------------------------
    def tokens(self) -> dict[str, str]:
        if self._tokens is not None:
            return self._tokens
        user = self.config["access_token"]
        tokens: dict[str, str] = {}
        wanted = set(self.page_ids)
        try:
            for item in self.g.pages("me/accounts", {"fields": "id,access_token", "limit": 100}, user):
                if item.get("id") in wanted and item.get("access_token"):
                    tokens[item["id"]] = item["access_token"]
        except GraphError as exc:
            if exc.code == 190:
                raise AccessLost("*", f"Facebook refused the sign-in ({exc.message[:200]})") from None
            raise
        for pid in self.page_ids:
            if pid in tokens:
                continue
            try:
                body = self.g.get(pid, {"fields": "access_token"}, user)
            except GraphError as exc:
                raise AccessLost(pid, f"Facebook refused its Page token ({exc.message[:200]})") from None
            if not body.get("access_token"):
                raise AccessLost(pid, "Facebook gave no Page token for it")
            tokens[pid] = body["access_token"]
        self._tokens = tokens
        return tokens

    def token(self, page_id: str) -> str:
        return self.tokens()[page_id]

    # --- objects -------------------------------------------------------------------------------
    def _fields_get(self, kind: str, fields: list[Any], fetch: Any) -> Any:
        """fetch(rendered fields) with the fields Meta refuses dropped (logged once per field)."""
        refused = self.refused_fields.setdefault(kind, set())
        while True:
            current = fields
            for name in refused:
                current = without(current, name)
            try:
                return fetch(render(current))
            except GraphError as exc:
                m = _REFUSED_FIELD.search(exc.message) if exc.code in (100, 12) else None
                name = (m.group(1) or m.group(2)) if m else None
                if not name or name in refused or name == "id":
                    raise
                refused.add(name)
                notice("field_refused", object=kind, field=name, message=exc.message[:200])

    def page(self, page_id: str) -> dict[str, Any]:
        token = self.token(page_id)
        return self._fields_get("page", PAGE_FIELDS, lambda f: self.g.get(page_id, {"fields": f}, token))

    def _post_since(self, page_id: str) -> date:
        bookmark = self._initial_bookmark("post_history", page_id)
        first = self.start_day
        if bookmark:
            first = max(first, day(bookmark) - timedelta(days=self.post_lookback_days))
        return first

    def posts(self, page_id: str) -> list[dict[str, Any]]:
        """The Page's posts created since the post window: start_date on a first sync, else the
        post_history bookmark less post_lookback_days (so recent posts' counts stay current)."""
        if page_id not in self._posts:
            token = self.token(page_id)
            since = self._post_since(page_id)
            params = {"since": since.isoformat(), "limit": 50}
            self._posts[page_id] = self._fields_get(
                "post", POST_FIELDS, lambda f: list(self.g.pages(f"{page_id}/posts", {**params, "fields": f}, token))
            )
        return self._posts[page_id]

    def insight_posts(self, page_id: str) -> list[dict[str, Any]]:
        """Posts whose insights are read this run: created within post_lookback_days."""
        first = max(self.start_day, self.today - timedelta(days=self.post_lookback_days))
        return [p for p in self.posts(page_id) if p.get("created_time") and day(p["created_time"]) >= first]

    def videos(self, page_id: str) -> list[dict[str, Any]]:
        if page_id not in self._videos:
            token = self.token(page_id)
            self._videos[page_id] = self._fields_get(
                "video", VIDEO_FIELDS, lambda f: list(self.g.pages(f"{page_id}/videos", {"fields": f, "limit": 50}, token))
            )
        return self._videos[page_id]

    def reels(self, page_id: str) -> list[dict[str, Any]]:
        if page_id not in self._reels:
            token = self.token(page_id)
            self._reels[page_id] = self._fields_get(
                "reel", REEL_FIELDS, lambda f: list(self.g.pages(f"{page_id}/video_reels", {"fields": f, "limit": 50}, token))
            )
        return self._reels[page_id]

    def insight_reels(self, page_id: str) -> list[dict[str, Any]]:
        first = max(self.start_day, self.today - timedelta(days=self.post_lookback_days))
        return [r for r in self.reels(page_id) if r.get("created_time") and day(r["created_time"]) >= first]

    # --- state ---------------------------------------------------------------------------------
    def _initial_bookmark(self, stream: str, page_id: str) -> str | None:
        state = (self.initial_state.get("bookmarks") or {}).get(stream) or {}
        for part in state.get("partitions") or []:
            if (part.get("context") or {}).get("page_id") == page_id:
                return part.get("replication_key_value")
        return None

    def daily_range(self, bookmark: str | None) -> tuple[date, date]:
        first = self.start_day
        if bookmark:
            first = max(first, day(bookmark) - timedelta(days=self.lookback_days))
        first = max(first, self.today - timedelta(days=KEEP_DAYS))
        return first, self.end_day

    # --- insights ------------------------------------------------------------------------------
    def _insights_once(self, path: str, metrics: list[str], params: dict[str, Any], token: str) -> list[dict[str, Any]]:
        body = self.g.get(path, {**params, "metric": ",".join(metrics)}, token)
        return [e for e in body.get("data") or [] if isinstance(e, dict)]

    def insights(self, path: str, metrics: list[str], params: dict[str, Any], token: str) -> list[dict[str, Any]]:
        """Insight entries for the metrics Meta serves. A request Meta refuses for an invalid
        metric is sent again metric by metric; the invalid ones are skipped for the rest of the run."""
        wanted = [m for m in metrics if m not in self.refused_metrics]
        if not wanted:
            return []
        try:
            return self._insights_once(path, wanted, params, token)
        except GraphError as exc:
            if exc.code != 100 or "metric" not in exc.message.lower():
                raise
            if len(wanted) == 1:
                self.refused_metrics.add(wanted[0])
                notice("metric_refused", metric=wanted[0], message=exc.message[:200])
                return []
        out: list[dict[str, Any]] = []
        for m in wanted:
            out += self.insights(path, [m], params, token)
        return out

    def windows(self, first: date, last: date) -> Iterator[tuple[date, date]]:
        start = first
        while start <= last:
            end = min(last, start + timedelta(days=WINDOW_DAYS - 1))
            yield start, end
            start = end + timedelta(days=1)

    def table_rows(self, table: str, page_id: str, entity_id: str, entries: Iterable[dict[str, Any]], *, lifetime: bool) -> list[dict[str, Any]]:
        """Meta's insight entries -> the table's rows, one per date (and breakdown value)."""
        level, period, metrics, bcol, bparam, _btype = INSIGHT_TABLES[table]
        entity_col = {"page": "page_id", "post": "post_id", "reel": "reel_id"}[level]
        rows: dict[tuple[Any, Any], dict[str, Any]] = {}

        def put(when: str, key: Any, metric: str, value: Any) -> None:
            if bcol:
                if key is None:
                    return
                key = _breakdown_value(bcol, key)
            row = rows.setdefault((when, key), {entity_col: entity_id, "page_id": page_id, "date": when, **({bcol: key} if bcol else {})})
            row[column_name(metric)] = value

        for e in entries:
            name = METRIC_ALIASES.get(e.get("name"), e.get("name"))
            if name not in metrics:
                continue
            if e.get("period") and e["period"] != period:
                continue
            for v in e.get("values") or []:
                when = self.snapshot if lifetime else covered_day(v.get("end_time"))
                if not when:
                    continue
                value = v.get("value")
                if isinstance(value, dict):
                    for k, x in value.items():
                        put(when, k, name, x)
                elif isinstance(value, list):
                    for item in value:
                        if isinstance(item, dict):
                            dims = item.get("dimension_values") or [item.get("key")]
                            put(when, dims[0] if dims else None, name, item.get("value"))
                elif not bcol:
                    put(when, None, name, value)
                elif bparam:
                    for k, x in _breakdown_results(v, e):
                        put(when, k, name, x)
            if lifetime and not e.get("values") and bcol:
                for k, x in _breakdown_results({}, e):
                    put(self.snapshot, k, name, x)
        return list(rows.values())

    @staticmethod
    def group(level: str, period: str, bparam: str | None) -> list[str]:
        """Every metric of the tables read with the same request: same level, period and breakdown."""
        out: list[str] = []
        for lv, pd, metrics, _bcol, bp, _ in INSIGHT_TABLES.values():
            if (lv, pd, bp) == (level, period, bparam):
                out += [m for m in metrics if m not in out]
        return out

    def _entries(self, path: str, level: str, period: str, bparam: str | None, token: str, since: date | None, until: date | None) -> list[dict[str, Any]]:
        key = (path, period, bparam, since, until)
        if key not in self._cache:
            params: dict[str, Any] = {"period": period}
            if bparam:
                params["breakdown"] = bparam
            if since is not None and until is not None:
                params["since"] = since.isoformat()
                params["until"] = (until + timedelta(days=1)).isoformat()
            try:
                self._cache[key] = self.insights(path, self.group(level, period, bparam), params, token)
            except GraphError as exc:
                self._cache[key] = exc
        cached = self._cache[key]
        if isinstance(cached, GraphError):
            raise cached
        return cached

    def page_daily(self, table: str, page_id: str, first: date, last: date) -> list[dict[str, Any]]:
        level, period, _metrics, _bcol, bparam, _ = INSIGHT_TABLES[table]
        token = self.token(page_id)
        out: list[dict[str, Any]] = []
        for start, end in self.windows(first, last):
            try:
                entries = self._entries(f"{page_id}/insights", level, period, bparam, token, start, end)
            except GraphError as exc:
                # (#10)/(#200): the sign-in lacks read_insights for this Page; its other tables load.
                if exc.code not in (10, 200):
                    raise
                key = (page_id, "insights", "noticed")
                if key not in self._cache:
                    self._cache[key] = True
                    notice("insights_refused", level=level, period=period, object=page_id, message=exc.message[:200])
                return out
            out += self.table_rows(table, page_id, page_id, entries, lifetime=False)
        return out

    def object_insights(self, table: str, page_id: str, obj: dict[str, Any]) -> list[dict[str, Any]]:
        """A post's or reel's insights for one table: lifetime (the run day's snapshot), or daily
        from the day it was created (not before start_date)."""
        level, period, _metrics, _bcol, bparam, _ = INSIGHT_TABLES[table]
        token = self.token(page_id)
        path = f"{obj['id']}/video_insights" if level == "reel" else f"{obj['id']}/insights"
        try:
            if period == "lifetime":
                entries = self._entries(path, level, period, bparam, token, None, None)
                return self.table_rows(table, page_id, obj["id"], entries, lifetime=True)
            first = max(self.start_day, day(obj["created_time"]), self.today - timedelta(days=KEEP_DAYS))
            out: list[dict[str, Any]] = []
            for start, end in self.windows(first, self.end_day):
                entries = self._entries(path, level, period, bparam, token, start, end)
                out += self.table_rows(table, page_id, obj["id"], entries, lifetime=False)
            return out
        except GraphError as exc:
            key = (path, period, bparam, "noticed")
            if key not in self._cache:
                self._cache[key] = True
                notice("insights_refused", level=level, period=period, object=obj["id"], message=exc.message[:200])
            return []


def _breakdown_value(column: str, key: Any) -> Any:
    if column.startswith("is_from_"):
        if isinstance(key, bool):
            return key
        return str(key).strip().lower() in ("true", "1", "yes")
    if column == "video_interval":
        try:
            return int(key)
        except (TypeError, ValueError):
            return None
    return str(key)


def _breakdown_results(value: dict[str, Any], entry: dict[str, Any]) -> Iterator[tuple[Any, Any]]:
    """Breakdown results in the total_value/breakdowns shape: [{dimension_keys, results:
    [{dimension_values: [...], value}]}]."""
    for source in (value, value.get("total_value") or {}, entry.get("total_value") or {}, entry):
        for b in (source.get("breakdowns") or []) if isinstance(source, dict) else []:
            for r in b.get("results") or []:
                dims = r.get("dimension_values") or []
                if dims:
                    yield dims[0], r.get("value")
            return
