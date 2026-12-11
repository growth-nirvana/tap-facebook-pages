"""The streams: one per Fivetran Facebook Pages table (schemas.TABLES), with its columns.

Every row has page_id, so a loader can replace or merge one Page's rows.

How each group is read:
- page: the Page's fields, each run.
- post_history and its parts (attachments, tagged profiles, video properties): the Page's posts
  created since the post_history bookmark less post_lookback_days (first sync: start_date).
- page_video_history, page_video_thumbnail, reel_history: every video and reel of the Page.
- daily_page_* / unique_daily_page_*: a row a day (date = the day covered, midnight UTC), from each Page's
  bookmark less lookback_days (first sync: start_date), Meta keeping two years.
- *_post_* / *_reel_* insights: for posts and reels created within post_lookback_days. Lifetime
  tables get a row per post per run day (date = the run's day, midnight UTC), as Fivetran keeps
  them; daily tables a row per post per day since the post was created.

Comments are never read (no post_comment_history, no pages_read_user_content).
"""

from __future__ import annotations

import logging
import typing as t
from collections.abc import Iterable

from singer_sdk import Stream
from singer_sdk import typing as th

from tap_facebook_pages.schemas import INSIGHT_TABLES, TABLES, columns
from tap_facebook_pages.source import as_json, iso

if t.TYPE_CHECKING:
    from tap_facebook_pages.source import Source
    from tap_facebook_pages.tap import TapFacebookPages

log = logging.getLogger("tap-facebook-pages")

_TYPES = {
    "string": th.StringType,
    "timestamp": th.DateTimeType,
    "boolean": th.BooleanType,
    "integer": th.IntegerType,
    "number": th.NumberType,
}


def build_schema(table: str) -> tuple[dict, list[str]]:
    props, keys = [], []
    for name, typ, key in columns(table):
        props.append(th.Property(name, _TYPES[typ], required=key))
        if key:
            keys.append(name)
    return th.PropertiesList(*props).to_dict(), keys


class FacebookPagesStream(Stream):
    """A Fivetran table, read Page by Page. rows() yields dicts; other columns are dropped, missing ones null."""

    replication_key = None
    state_partitioning_keys: t.ClassVar[list[str]] = ["page_id"]
    is_sorted = False

    def __init__(self, tap: TapFacebookPages) -> None:
        schema, keys = build_schema(self.name)
        super().__init__(tap=tap, schema=schema, name=self.name)
        self.primary_keys = keys
        self._types = {name: typ for name, typ, _ in columns(self.name)}

    @property
    def src(self) -> Source:
        return self._tap.source

    @property
    def partitions(self) -> list[dict] | None:
        return [{"page_id": p} for p in self.src.page_ids]

    def rows(self, page_id: str) -> Iterable[dict]:
        return []

    def get_records(self, context: dict | None) -> Iterable[dict]:
        assert context is not None
        page_id = context["page_id"]
        for row in self.rows(page_id):
            out = {}
            for name, typ in self._types.items():
                value = row.get(name)
                if typ == "timestamp":
                    value = iso(value)
                elif typ == "string" and value is not None and not isinstance(value, str):
                    value = as_json(value) if isinstance(value, (dict, list)) else str(value)
                out[name] = value
            out["page_id"] = page_id
            yield out


def stream(name: str, base: type = FacebookPagesStream, **attrs: t.Any) -> type:
    return type("".join(p.title() for p in name.split("_")) + "Stream", (base,), {"name": name, **attrs})


# --- the Page, its posts, videos and reels ---------------------------------------------------


class PageStream(FacebookPagesStream):
    name = "page"

    def rows(self, page_id: str) -> Iterable[dict]:
        yield self.src.page(page_id)


class PostHistoryStream(FacebookPagesStream):
    name = "post_history"
    replication_key = "created_time"

    def rows(self, page_id: str) -> Iterable[dict]:
        for post in self.src.posts(page_id):
            privacy = post.get("privacy") or {}
            yield {
                **post,
                "privacy_allow": privacy.get("allow"),
                "privacy_deny": privacy.get("deny"),
                "privacy_description": privacy.get("description"),
                "privacy_friends": privacy.get("friends"),
                "privacy_value": privacy.get("value"),
                "share_count": (post.get("shares") or {}).get("count"),
            }


class PostAttachmentHistoryStream(FacebookPagesStream):
    name = "post_attachment_history"

    def rows(self, page_id: str) -> Iterable[dict]:
        for post in self.src.posts(page_id):
            index = 0
            for att in (post.get("attachments") or {}).get("data") or []:
                for item in [att, *((att.get("subattachments") or {}).get("data") or [])]:
                    media = item.get("media") or {}
                    image = media.get("image") or {}
                    target = item.get("target") or {}
                    yield {
                        "post_id": post["id"],
                        "updated_time": post.get("updated_time"),
                        "index": index,
                        "type": item.get("type"),
                        "media_type": item.get("media_type"),
                        "url": item.get("url"),
                        "target_id": target.get("id"),
                        "target_url": target.get("url"),
                        "media_image_src": image.get("src"),
                        "media_image_height": image.get("height"),
                        "media_image_width": image.get("width"),
                        "media_source": media.get("source"),
                        "unshimmed_url": item.get("unshimmed_url"),
                    }
                    index += 1


class PostTaggedProfileHistoryStream(FacebookPagesStream):
    name = "post_tagged_profile_history"

    def rows(self, page_id: str) -> Iterable[dict]:
        for post in self.src.posts(page_id):
            for index, tag in enumerate(post.get("message_tags") or []):
                yield {
                    "post_id": post["id"],
                    "updated_time": post.get("updated_time"),
                    "index": index,
                    "length": tag.get("length"),
                    "id": tag.get("id"),
                    "name": tag.get("name"),
                    "offset": tag.get("offset"),
                    "type": tag.get("type"),
                }


class PostVideoPropertyHistoryStream(FacebookPagesStream):
    name = "post_video_property_history"

    def rows(self, page_id: str) -> Iterable[dict]:
        for post in self.src.posts(page_id):
            for index, prop in enumerate(post.get("properties") or []):
                yield {
                    "post_id": post["id"],
                    "updated_time": post.get("updated_time"),
                    "index": index,
                    "name": prop.get("name"),
                    "text": prop.get("text"),
                    "href": prop.get("href"),
                }


class PageVideoHistoryStream(FacebookPagesStream):
    name = "page_video_history"

    def rows(self, page_id: str) -> Iterable[dict]:
        for video in self.src.videos(page_id):
            yield {**video, "from_object": video.get("from")}


class PageVideoThumbnailStream(FacebookPagesStream):
    name = "page_video_thumbnail"

    def rows(self, page_id: str) -> Iterable[dict]:
        for video in self.src.videos(page_id):
            for thumb in (video.get("thumbnails") or {}).get("data") or []:
                yield {**thumb, "video_id": video["id"]}


class ReelHistoryStream(FacebookPagesStream):
    name = "reel_history"

    def rows(self, page_id: str) -> Iterable[dict]:
        for reel in self.src.reels(page_id):
            status = reel.get("status") or {}
            yield {
                **reel,
                "from_object": reel.get("from"),
                "status_processing_progress": status.get("processing_progress"),
                "status_value": status.get("video_status"),
            }


# --- insights ----------------------------------------------------------------------------------


class PageDailyInsightsStream(FacebookPagesStream):
    """Daily Page insights. Each Page keeps its own bookmark and re-reads lookback_days before it."""

    replication_key = "date"

    def rows(self, page_id: str) -> Iterable[dict]:
        bookmark = self.get_context_state({"page_id": page_id}).get("replication_key_value")
        first, last = self.src.daily_range(bookmark)
        if first > last:
            return []
        return self.src.page_daily(self.name, page_id, first, last)


class ObjectInsightsStream(FacebookPagesStream):
    """Insights of each post (or reel) created within post_lookback_days."""

    def rows(self, page_id: str) -> Iterable[dict]:
        level = INSIGHT_TABLES[self.name][0]
        objects = self.src.insight_reels(page_id) if level == "reel" else self.src.insight_posts(page_id)
        for obj in objects:
            yield from self.src.object_insights(self.name, page_id, obj)


def _insight_stream(table: str) -> type:
    base = PageDailyInsightsStream if INSIGHT_TABLES[table][0] == "page" else ObjectInsightsStream
    return stream(table, base)


_CONTENT = [
    PageStream,
    PostHistoryStream,
    PostAttachmentHistoryStream,
    PostTaggedProfileHistoryStream,
    PostVideoPropertyHistoryStream,
    PageVideoHistoryStream,
    PageVideoThumbnailStream,
    ReelHistoryStream,
]
STREAMS: list[type] = [*_CONTENT, *(_insight_stream(t) for t in INSIGHT_TABLES)]
assert [s.name for s in STREAMS] == TABLES, "every table has a stream"
