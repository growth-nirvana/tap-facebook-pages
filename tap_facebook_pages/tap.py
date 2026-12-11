"""Facebook Pages tap class."""

from __future__ import annotations

import copy
import logging
from typing import Any

from singer_sdk import Tap
from singer_sdk import typing as th

from tap_facebook_pages import streams
from tap_facebook_pages.client import API_VERSION, GraphClient
from tap_facebook_pages.source import AccessLost, Source

log = logging.getLogger("tap-facebook-pages")


class TapFacebookPages(Tap):
    """Facebook Pages: the Pages, their posts, videos and reels, and Page, post and reel insights,
    as Fivetran's tables (comments excepted)."""

    name = "tap-facebook-pages"

    config_jsonschema = th.PropertiesList(
        th.Property("access_token", th.StringType, required=True, secret=True, description="The person's user access token."),
        th.Property(
            "page_ids",
            th.CustomType({"type": ["string", "array"], "items": {"type": "string"}}),
            required=True,
            description="Pages to sync: a list of ids, or one comma-separated string.",
        ),
        th.Property("start_date", th.StringType, required=True, description="First day read on a first sync (YYYY-MM-DD or a timestamp)."),
        th.Property("end_date", th.StringType, description="Last day of daily insights (default today, UTC)."),
        th.Property(
            "lookback_days",
            th.IntegerType,
            default=3,
            description="Days before each daily Page insights bookmark read again every run (Meta restates recent days).",
        ),
        th.Property(
            "post_lookback_days",
            th.IntegerType,
            default=90,
            description="Posts and reels created within this many days have their insights read every run, and posts "
            "created since the post bookmark less this many days are read again (their counts change).",
        ),
        th.Property("api_version", th.StringType, default=API_VERSION, description="Graph API version."),
    ).to_dict()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self._source: Source | None = None
        super().__init__(*args, **kwargs)
        self._initial_state = copy.deepcopy(self.state)

    @property
    def source(self) -> Source:
        if self._source is None:
            client = GraphClient(api_version=self.config.get("api_version") or API_VERSION)
            self._source = Source(client, dict(self.config), self._initial_state)
        return self._source

    def discover_streams(self) -> list[streams.FacebookPagesStream]:
        return [cls(tap=self) for cls in streams.STREAMS]

    def load_streams(self) -> list[streams.FacebookPagesStream]:
        return self.discover_streams()

    def sync_all(self) -> None:
        try:
            # Every Page's token first: a Page the sign-in no longer reaches stops the run before
            # any stream writes it as empty.
            self.source.tokens()
            super().sync_all()
        except AccessLost as exc:
            log.error("%s", exc)
            raise
        finally:
            if self._source is not None:
                log.info("Graph API requests: %s", self._source.g.calls)


if __name__ == "__main__":
    TapFacebookPages.cli()
