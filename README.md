# tap-facebook-pages (Aria)

A Singer tap for Facebook Pages with Fivetran's Facebook Pages tables: the same table names,
columns and column types (Fivetran as of December 2026), comments excepted. Built with the
Meltano Singer SDK on Graph API v26.0.

## Config

```json
{
  "access_token": "a user access token (pages_show_list, pages_read_engagement, read_insights; business_management for Pages in a business portfolio)",
  "page_ids": "111,222",
  "start_date": "2026-01-01",
  "end_date": "2026-12-10",
  "lookback_days": 3,
  "post_lookback_days": 90
}
```

Each Page's own token is read from `/me/accounts`, or for a Page missing there (reached through a
business portfolio) from `/{page-id}?fields=access_token`. A Page the sign-in no longer reaches
stops the run (`FACEBOOK PAGE ACCESS LOST`).

## Tables

| Group | Tables | How they're read |
| --- | --- | --- |
| Page | `page` | Each run |
| Posts | `post_history`, `post_attachment_history`, `post_tagged_profile_history`, `post_video_property_history` | Posts created since the `post_history` bookmark less `post_lookback_days` (first sync: `start_date`) |
| Videos and reels | `page_video_history`, `page_video_thumbnail`, `reel_history` | Every video and reel, each run |
| Daily Page insights | `daily_page_metrics_total`, `daily_page_metrics_by_paid_organic`, `daily_page_metrics_by_paid_non_paid`, `daily_page_metrics_by_country`, `unique_daily_page_metrics_total`, `unique_daily_page_metrics_by_paid_non_paid` | A row a day (`date` = the day the values cover, midnight UTC: Meta's `end_time` less a day), from each Page's bookmark less `lookback_days` |
| Daily post insights | `daily_post_metrics_total`, `unique_daily_post_metrics_total` | Posts created within `post_lookback_days`, every day since the post was created |
| Lifetime post insights | `lifetime_post_metrics_total` and `_by_action_type`, `_by_age_gender`, `_by_country`, `_by_followers`, `_by_locale`, `_by_paid_organic`, `_by_type`, `_by_video_interval`; `unique_lifetime_post_metrics_total`, `unique_lifetime_post_metrics_by_action_type` | Posts created within `post_lookback_days`: a row per post per run day (`date` = the run's day, midnight UTC) |
| Reel insights | `lifetime_reel_metrics_total`, `lifetime_reel_metrics_by_type` | Reels created within `post_lookback_days`, per run day |

Every row has `page_id`. Comments (`post_comment_history`) are never read.

Metric columns are Meta's metric names with an underscore between letters and digits, as Fivetran
writes them (`page_video_complete_views_30s` → `page_video_complete_views_30_s`). Only metrics Meta
still serves are requested. A field or metric Meta refuses is dropped for the rest of the run and
logged once (`FACEBOOK PAGES NOTICE`); the table's other columns still load.

## Development

```
uv sync
uv run pytest
```
