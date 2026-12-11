"""Fivetran's Facebook Pages tables (https://fivetran.com/docs/connectors/applications/facebook-pages):
the same table names, columns and column types, as a live Fivetran connector has them in
December 2026 (Fivetran has already dropped the metrics Meta removed).

Each table is "column:type" pairs; a `*` marks a key column. Every table also has page_id (the
Page's id), so a loader can replace or merge one Page's rows; Fivetran has it only on some.

Comments (post_comment_history) are left out on purpose: never synced.
"""

from __future__ import annotations

S, T, B, I, N = "string", "timestamp", "boolean", "integer", "number"

PAGE_FIELDS = (
    "id:string*, category:string, name:string, app_id:string, birthday:string, can_checkin:boolean, can_post:boolean, "
    "category_list:string, checkins:integer, description:string, display_subtext:string, emails:string, fan_count:integer, "
    "followers_count:integer, global_brand_page_name:string, has_transitioned_to_new_page_experience:boolean, hometown:string, "
    "is_always_open:boolean, is_community_page:boolean, is_eligible_for_branded_content:boolean, "
    "is_messenger_bot_get_started_enabled:boolean, is_messenger_platform_bot:boolean, is_owned:boolean, "
    "is_permanently_closed:boolean, is_published:boolean, is_unclaimed:boolean, phone:string, place_type:string, "
    "price_range:string, promotion_eligible:boolean, promotion_ineligible_reason:string, single_line_address:string, "
    "talking_about_count:integer, username:string, website:string, were_here_count:integer"
)

_VIDEO_COMMON = (
    "id:string*, updated_time:timestamp, page_id:string, ad_breaks:string, backdated_time:timestamp, "
    "backdated_time_granularity:string, content_category:string, content_tags:string, created_time:timestamp, "
    "custom_labels:string, description:string, embed_html:string, embeddable:boolean, event:string"
)

TABLE_SPECS: dict[str, str] = {
    "page": PAGE_FIELDS,
    "post_history": (
        "id:string*, updated_time:timestamp, page_id:string, created_time:timestamp, full_picture:string, is_hidden:boolean, "
        "is_instagram_eligible:boolean, is_eligible_for_promotion:boolean, is_expired:boolean, is_published:boolean, "
        "message:string, parent_id:string, permalink_url:string, promotable_id:string, status_type:string, "
        "privacy_allow:string, privacy_deny:string, privacy_description:string, privacy_friends:string, "
        "privacy_value:string, share_count:integer"
    ),
    "post_attachment_history": (
        "post_id:string*, updated_time:timestamp, index:integer*, type:string, media_type:string, url:string, "
        "target_id:string, target_url:string, media_image_src:string, media_image_height:integer, "
        "media_image_width:integer, media_source:string, unshimmed_url:string"
    ),
    "post_tagged_profile_history": (
        "post_id:string*, updated_time:timestamp, index:integer*, length:integer, id:string, name:string, offset:integer, type:string"
    ),
    "post_video_property_history": "post_id:string*, updated_time:timestamp, index:integer*, name:string, text:string, href:string",
    "page_video_history": (
        _VIDEO_COMMON + ", format:string, icon:string, is_crosspost_video:boolean, is_crossposting_eligible:boolean, "
        "is_episode:boolean, is_instagram_eligible:boolean, length:number, live_status:string, permalink_url:string, "
        "picture:string, place:string, post_views:integer, premiere_living_room_status:string, privacy:string, "
        "published:boolean, scheduled_publish_time:timestamp, source:string, title:string, universal_video_id:string, "
        "views:integer, from_object:string"
    ),
    "page_video_thumbnail": (
        "id:string*, video_id:string*, height:integer, is_preferred:boolean, name:string, scale:number, uri:string, width:integer"
    ),
    "reel_history": (
        _VIDEO_COMMON + ", icon:string, is_crosspost_video:boolean, is_episode:boolean, is_instagram_eligible:boolean, "
        "length:number, live_status:string, permalink_url:string, place:string, premiere_living_room_status:string, "
        "published:boolean, scheduled_publish_time:timestamp, source:string, status_processing_progress:integer, "
        "status_value:string, title:string, universal_video_id:string, views:integer, from_object:string"
    ),
}

# Insight tables: (level, period, [metrics as Meta names them], breakdown column or None,
# Meta's `breakdown` parameter or None, the breakdown column's type).
# level: page (the Page's /insights), post (each post's /insights), reel (each reel's /video_insights).
# A metric whose value is an object ({"paid": 1, "unpaid": 2}) gives a row per key, the key in the
# breakdown column. Column names are Meta's with an underscore between letters and digits, as
# Fivetran writes them (page_video_complete_views_30s -> page_video_complete_views_30_s).
INSIGHT_TABLES: dict[str, tuple[str, str, list[str], str | None, str | None, str]] = {
    "daily_page_metrics_total": (
        "page",
        "day",
        [
            "page_media_view", "page_post_engagements", "page_daily_follows", "page_follows",
            "page_actions_post_reactions_like_total", "page_actions_post_reactions_love_total",
            "page_actions_post_reactions_wow_total", "page_actions_post_reactions_haha_total",
            "page_actions_post_reactions_sorry_total", "page_actions_post_reactions_anger_total",
            "page_total_actions", "page_views_total", "page_video_views", "page_video_views_paid",
            "page_video_views_organic", "page_video_views_autoplayed", "page_video_views_click_to_play",
            "page_video_repeat_views", "page_video_complete_views_30s", "page_video_complete_views_30s_paid",
            "page_video_complete_views_30s_organic", "page_video_complete_views_30s_autoplayed",
            "page_video_complete_views_30s_click_to_play", "page_video_complete_views_30s_repeat_views",
            "page_video_view_time",
        ],
        None, None, S,
    ),  # fmt: skip
    "daily_page_metrics_by_paid_organic": ("page", "day", ["page_media_view"], "is_from_ads", "is_from_ads", B),
    "daily_page_metrics_by_paid_non_paid": ("page", "day", ["page_video_views_by_paid_non_paid"], "paid_non_paid", None, S),
    "daily_page_metrics_by_country": ("page", "day", ["page_follows_country"], "country", None, S),
    "unique_daily_page_metrics_total": (
        "page",
        "day",
        [
            "page_total_media_view_unique", "page_daily_follows_unique", "page_daily_unfollows_unique",
            "page_video_views_unique", "page_video_complete_views_30s_unique",
        ],
        None, None, S,
    ),  # fmt: skip
    "unique_daily_page_metrics_by_paid_non_paid": (
        "page", "day", ["page_fan_adds_by_paid_non_paid_unique"], "paid_non_paid", None, S,
    ),  # fmt: skip
    "daily_post_metrics_total": (
        "post",
        "day",
        [
            "post_video_views_organic", "post_video_views_paid", "post_video_views",
            "post_video_views_60s_excludes_shorter", "post_video_view_time", "post_video_view_time_organic",
            "post_video_ad_break_ad_impressions", "post_video_ad_break_earnings", "post_video_ad_break_ad_cpm",
        ],
        None, None, S,
    ),  # fmt: skip
    "unique_daily_post_metrics_total": ("post", "day", ["post_video_views_unique"], None, None, S),
    "lifetime_post_metrics_total": (
        "post",
        "lifetime",
        [
            "post_clicks", "post_media_view", "post_reactions_like_total", "post_reactions_love_total",
            "post_reactions_wow_total", "post_reactions_haha_total", "post_reactions_sorry_total",
            "post_reactions_anger_total", "post_video_avg_time_watched", "post_video_complete_views_organic",
            "post_video_complete_views_paid", "post_video_length", "post_video_views_organic",
            "post_video_views_paid", "post_video_views", "post_video_views_autoplayed",
            "post_video_views_clicked_to_play", "post_video_views_15s", "post_video_views_60s_excludes_shorter",
            "post_video_views_sound_on", "post_video_view_time", "post_video_view_time_organic",
            "post_video_complete_views_30s_autoplayed", "post_video_complete_views_30s_clicked_to_play",
            "post_video_complete_views_30s_organic", "post_video_complete_views_30s_paid",
            "post_video_ad_break_ad_impressions", "post_video_ad_break_earnings", "post_video_ad_break_ad_cpm",
        ],
        None, None, S,
    ),  # fmt: skip
    "lifetime_post_metrics_by_action_type": ("post", "lifetime", ["post_activity_by_action_type"], "action_type", None, S),
    "lifetime_post_metrics_by_age_gender": (
        "post", "lifetime", ["post_video_view_time_by_age_bucket_and_gender"], "age_gender", None, S,
    ),  # fmt: skip
    "lifetime_post_metrics_by_country": ("post", "lifetime", ["post_video_view_time_by_country_id"], "country", None, S),
    "lifetime_post_metrics_by_followers": ("post", "lifetime", ["post_media_view"], "is_from_followers", "is_from_followers", B),
    "lifetime_post_metrics_by_locale": ("post", "lifetime", ["post_video_view_time_by_region_id"], "locale", None, S),
    "lifetime_post_metrics_by_paid_organic": ("post", "lifetime", ["post_media_view"], "is_from_ads", "is_from_ads", B),
    "lifetime_post_metrics_by_type": (
        "post", "lifetime", ["post_clicks_by_type", "post_reactions_by_type_total"], "type", None, S,
    ),  # fmt: skip
    "lifetime_post_metrics_by_video_interval": (
        "post",
        "lifetime",
        ["post_video_retention_graph", "post_video_retention_graph_clicked_to_play", "post_video_retention_graph_autoplayed"],
        "video_interval", None, I,
    ),  # fmt: skip
    "unique_lifetime_post_metrics_total": (
        "post",
        "lifetime",
        [
            "post_total_media_view_unique", "post_video_complete_views_organic_unique",
            "post_video_complete_views_paid_unique", "post_video_views_organic_unique",
            "post_video_views_paid_unique", "post_video_views_unique", "post_video_complete_views_30s_unique",
        ],
        None, None, S,
    ),  # fmt: skip
    "unique_lifetime_post_metrics_by_action_type": (
        "post", "lifetime", ["post_activity_by_action_type_unique"], "action_type", None, S,
    ),  # fmt: skip
    "lifetime_reel_metrics_total": (
        "reel",
        "lifetime",
        ["blue_reels_play_count", "post_video_avg_time_watched", "post_video_followers", "post_video_view_time"],
        None, None, S,
    ),  # fmt: skip
    "lifetime_reel_metrics_by_type": (
        "reel", "lifetime", ["post_video_likes_by_reaction_type", "post_video_social_actions"], "type", None, S,
    ),  # fmt: skip
}

# Metric columns Fivetran types INT64 (the rest are FLOAT64).
INT_METRIC_COLUMNS = {
    ("daily_page_metrics_by_paid_organic", "page_media_view"),
    ("lifetime_post_metrics_by_followers", "post_media_view"),
    ("lifetime_post_metrics_by_paid_organic", "post_media_view"),
}

ENTITY_COLUMN = {"page": "page_id", "post": "post_id", "reel": "reel_id"}


def column_name(metric: str) -> str:
    """Fivetran's column for a Meta metric: an underscore between a letter and a digit."""
    out = []
    for i, ch in enumerate(metric):
        if i and ch.isalnum() and metric[i - 1].isalnum() and ch.isdigit() != metric[i - 1].isdigit():
            out.append("_")
        out.append(ch)
    return "".join(out)


def parse(spec: str) -> list[tuple[str, str, bool]]:
    out = []
    for part in spec.split(","):
        name, typ = part.strip().split(":")
        key = typ.endswith("*")
        out.append((name, typ.rstrip("*"), key))
    return out


def insight_columns(table: str) -> list[tuple[str, str, bool]]:
    level, _period, metrics, bcol, _bparam, btype = INSIGHT_TABLES[table]
    cols = [(ENTITY_COLUMN[level], S, True), ("date", T, True)]
    if bcol:
        cols.append((bcol, btype, True))
    for m in metrics:
        col = column_name(m)
        cols.append((col, I if (table, col) in INT_METRIC_COLUMNS else N, False))
    return cols


def columns(table: str) -> list[tuple[str, str, bool]]:
    """(column, type, key) for a table, page_id included."""
    cols = insight_columns(table) if table in INSIGHT_TABLES else parse(TABLE_SPECS[table])
    if not any(c == "page_id" for c, _, _ in cols):
        cols.append(("page_id", S, False))
    return cols


TABLES = [*TABLE_SPECS, *INSIGHT_TABLES]
