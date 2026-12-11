"""The tap against a fake Graph API answering in the shapes Meta documents (Page Insights,
https://developers.facebook.com/docs/platforminsights/page): the requests it makes and the rows."""

from __future__ import annotations

import json
from datetime import date
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from tap_facebook_pages import source as source_mod
from tap_facebook_pages.client import GraphClient, GraphError
from tap_facebook_pages.schemas import INSIGHT_TABLES, TABLES, column_name, columns
from tap_facebook_pages.source import ACCESS_LOST_MARKER, AccessLost, Source
from tap_facebook_pages.streams import STREAMS
from tap_facebook_pages.tap import TapFacebookPages

TODAY = date(2026, 12, 10)
CONFIG = {"access_token": "user-token", "page_ids": "111,222", "start_date": "2026-12-01"}
DICT_METRICS = {
    "page_video_views_by_paid_non_paid": {"paid": 1, "unpaid": 2, "total": 3},
    "page_fan_adds_by_paid_non_paid_unique": {"paid": 0, "unpaid": 4, "total": 4},
    "page_follows_country": {"US": 10, "MC": 1},
    "post_activity_by_action_type": {"like": 5, "share": 1},
    "post_activity_by_action_type_unique": {"like": 4},
    "post_video_view_time_by_age_bucket_and_gender": {"F.65+": 9},
    "post_video_view_time_by_country_id": {"Lithuania (LT)": 3},
    "post_video_view_time_by_region_id": {"Telangana - India": 2},
    "post_clicks_by_type": {"link clicks": 6, "photo view": 1},
    "post_reactions_by_type_total": {"like": 5, "love": 2},
    "post_video_retention_graph": {"0": 1.0, "1": 0.5},
    "post_video_retention_graph_clicked_to_play": {"0": 1.0},
    "post_video_retention_graph_autoplayed": {"1": 0.25},
    "post_video_likes_by_reaction_type": {"REACTION_LIKE": 3},
    "post_video_social_actions": {"SHARE": 1, "COMMENT": 2},
}
INVALID = {"page_views_total"}  # a metric this fake Meta calls invalid


class Response:
    def __init__(self, status: int, body: Any) -> None:
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self) -> Any:
        return self._body


def err(code: int, message: str, status: int = 400) -> Response:
    return Response(status, {"error": {"code": code, "message": message, "type": "OAuthException"}})


class FakeGraph:
    """Meta for a person who manages Page 111 directly and Page 222 through a business portfolio."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.refuse_page_field = "app_id"
        self.throttle_once = True

    def get(self, url: str, params: dict | None, timeout: int) -> Response:
        parsed = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        q.update({k: str(v) for k, v in (params or {}).items()})
        path = parsed.path
        assert path.startswith("/v26.0/"), path
        path = path[len("/v26.0/") :]
        self.calls.append((path, q))
        token = q.get("access_token")
        if path == "me/accounts":
            assert token == "user-token"
            return Response(200, {"data": [{"id": "111", "access_token": "pt111"}, {"id": "999", "access_token": "x"}]})
        if path == "222" and q.get("fields") == "access_token":
            assert token == "user-token"
            return Response(200, {"id": "222", "access_token": "pt222"})
        page = path.split("/")[0].split("_")[0]
        assert token == f"pt{page}", (path, token)
        if path in ("111", "222"):
            fields = q["fields"].split(",")
            if self.refuse_page_field in fields:
                return err(100, f"(#100) Tried accessing nonexisting field ({self.refuse_page_field}) on node type (Page)")
            return Response(200, {f: _page_value(path, f) for f in fields if f != "category_list"} | {"category_list": [{"id": "1", "name": "Brand"}]})
        if path.endswith("/posts"):
            if "after" not in q:
                return Response(200, {"data": [_post(page, "1", "2026-12-08T10:00:00+0000")], "paging": {"next": f"https://graph.facebook.com/v26.0/{page}/posts?access_token=pt{page}&after=c1"}})
            return Response(200, {"data": [_post(page, "2", "2026-12-02T10:00:00+0000", attachments=False)]})
        if path.endswith("/videos"):
            return Response(200, {"data": [{"id": f"{page}_v", "title": "Video", "from": {"id": page, "name": "P"}, "format": [{"filter": "native"}], "length": 12.5, "created_time": "2026-12-03T00:00:00+0000", "thumbnails": {"data": [{"id": "t1", "uri": "https://x/t1.jpg", "is_preferred": True, "height": 100, "width": 200, "scale": 1}]}}]})
        if path.endswith("/video_reels"):
            return Response(200, {"data": [{"id": f"{page}_9r", "description": "Reel", "created_time": "2026-12-05T00:00:00+0000", "status": {"video_status": "ready", "processing_progress": 100}}]})
        if path.endswith("/insights") or path.endswith("/video_insights"):
            if self.throttle_once and path.endswith("/video_insights"):
                self.throttle_once = False
                return err(17, "(#17) User request limit reached")
            metrics = q["metric"].split(",")
            bad = [m for m in metrics if m in INVALID]
            if bad:
                return err(100, "(#100) The value must be a valid insights metric")
            return Response(200, {"data": [_entry(m, q) for m in metrics]})
        raise AssertionError(f"unexpected request {path} {q}")


def _page_value(page: str, field: str) -> Any:
    return {"id": page, "name": f"Page {page}", "fan_count": 120, "followers_count": 130, "can_post": True, "emails": ["a@b.c"]}.get(field)


def _post(page: str, n: str, created: str, attachments: bool = True) -> dict[str, Any]:
    post: dict[str, Any] = {
        "id": f"{page}_{n}",
        "created_time": created,
        "updated_time": created,
        "message": "Hello",
        "status_type": "added_photos",
        "privacy": {"value": "EVERYONE", "description": "Public", "friends": "", "allow": "", "deny": ""},
        "shares": {"count": 3},
        "is_published": True,
        "message_tags": [{"id": "77", "name": "Someone", "type": "page", "offset": 0, "length": 7}],
        "properties": [{"name": "Length", "text": "00:12"}],
    }
    if attachments:
        sub = {"type": "photo", "media": {"image": {"src": "https://x/2.jpg", "height": 10, "width": 20}}, "url": "https://fb/2"}
        post["attachments"] = {"data": [{"type": "album", "media_type": "album", "url": "https://fb/1", "target": {"id": "5", "url": "https://fb/t"}, "media": {"image": {"src": "https://x/1.jpg", "height": 1, "width": 2}}, "subattachments": {"data": [sub]}}]}
    return post


def _entry(metric: str, q: dict[str, str]) -> dict[str, Any]:
    period = q.get("period", "day")
    if period == "lifetime":
        values = [{"value": DICT_METRICS.get(metric, 7)}]
        if q.get("breakdown"):
            values = [{"value": {"true": 2, "false": 5}}]
    else:
        values = [
            {"value": DICT_METRICS.get(metric, 1), "end_time": "2026-12-02T08:00:00+0000"},
            {"value": DICT_METRICS.get(metric, 2), "end_time": "2026-12-03T08:00:00+0000"},
        ]
        if q.get("breakdown"):
            values = [{"value": {"true": 3, "false": 4}, "end_time": "2026-12-02T08:00:00+0000"}]
    name = "total_video_ad_break_ad_impressions" if metric == "post_video_ad_break_ad_impressions" else metric
    return {"name": name, "period": period, "values": values, "title": metric, "id": f"x/insights/{metric}/{period}"}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGraph:
    g = FakeGraph()
    monkeypatch.setattr(source_mod, "datetime", _Frozen)
    orig = GraphClient.__init__

    def init(self: GraphClient, **kw: Any) -> None:
        orig(self, **{**kw, "session": g, "sleep": lambda s: None})

    monkeypatch.setattr(GraphClient, "__init__", init)
    return g


class _Frozen(source_mod.datetime):  # type: ignore[misc,name-defined]
    @classmethod
    def now(cls, tz: Any = None) -> Any:
        return source_mod.datetime(2026, 12, 10, 18, 0, tzinfo=tz)


def run(capsys: pytest.CaptureFixture[str], config: dict[str, Any] | None = None, state: dict | None = None) -> dict[str, list[dict]]:
    tap = TapFacebookPages(config=config or CONFIG, state=state or {})
    tap.sync_all()
    out: dict[str, list[dict]] = {}
    for line in capsys.readouterr().out.splitlines():
        msg = json.loads(line)
        if msg["type"] == "RECORD":
            out.setdefault(msg["stream"], []).append(msg["record"])
    return out


def test_every_fivetran_table_but_comments_has_a_stream() -> None:
    assert [s.name for s in STREAMS] == TABLES
    assert len(TABLES) == 29
    assert not any("comment" in t for t in TABLES)
    for t in TABLES:
        assert any(c == "page_id" for c, _, _ in columns(t))


def test_fivetran_column_names() -> None:
    assert column_name("page_video_complete_views_30s_paid") == "page_video_complete_views_30_s_paid"
    assert column_name("post_video_views_60s_excludes_shorter") == "post_video_views_60_s_excludes_shorter"
    assert column_name("post_video_views_15s") == "post_video_views_15_s"
    assert column_name("page_media_view") == "page_media_view"


def test_full_sync(fake: FakeGraph, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture) -> None:
    rows = run(capsys)
    assert set(rows) == set(TABLES), set(TABLES) - set(rows)

    # Page 222's token came by id (not in /me/accounts); the refused page field was dropped.
    assert ("222", {"fields": "access_token", "access_token": "user-token"}) in fake.calls
    pages = {r["id"]: r for r in rows["page"]}
    assert pages["111"]["name"] == "Page 111" and pages["111"]["app_id"] is None
    assert pages["222"]["category_list"] == '[{"id":"1","name":"Brand"}]'
    assert pages["111"]["emails"] == '["a@b.c"]'

    posts = {r["id"]: r for r in rows["post_history"]}
    assert set(posts) == {"111_1", "111_2", "222_1", "222_2"}
    assert posts["111_1"]["share_count"] == 3 and posts["111_1"]["privacy_value"] == "EVERYONE"
    att = [r for r in rows["post_attachment_history"] if r["post_id"] == "111_1"]
    assert [(r["index"], r["type"], r["media_image_src"]) for r in att] == [(0, "album", "https://x/1.jpg"), (1, "photo", "https://x/2.jpg")]
    assert rows["post_tagged_profile_history"][0]["name"] == "Someone"
    assert rows["post_video_property_history"][0]["text"] == "00:12"
    assert rows["page_video_history"][0]["from_object"] == '{"id":"111","name":"P"}'
    assert rows["page_video_thumbnail"][0]["video_id"] == "111_v"
    reel = rows["reel_history"][0]
    assert reel["status_value"] == "ready" and reel["status_processing_progress"] == 100

    daily = [r for r in rows["daily_page_metrics_total"] if r["page_id"] == "111"]
    # date = the day each value covers (Meta's end_time less a day).
    assert [r["date"] for r in daily] == ["2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"]
    assert daily[0]["page_media_view"] == 1 and daily[1]["page_video_complete_views_30_s"] == 2
    # Meta called page_views_total invalid: left empty, the rest loaded, and it's asked for no more.
    assert daily[0]["page_views_total"] is None
    assert "metric_refused" in caplog.text
    assert sum("page_views_total" in q.get("metric", "") for _, q in fake.calls) == 2

    paid = {(r["is_from_ads"]): r["page_media_view"] for r in rows["daily_page_metrics_by_paid_organic"] if r["page_id"] == "111"}
    assert paid == {True: 3, False: 4}
    pnp = {r["paid_non_paid"]: r["page_video_views_by_paid_non_paid"] for r in rows["daily_page_metrics_by_paid_non_paid"] if r["page_id"] == "111" and r["date"].startswith("2026-12-01")}
    assert pnp == {"paid": 1, "unpaid": 2, "total": 3}
    assert {r["country"] for r in rows["daily_page_metrics_by_country"]} == {"US", "MC"}

    # Lifetime insights: one snapshot row per post on the run's day.
    life = [r for r in rows["lifetime_post_metrics_total"] if r["post_id"] == "111_1"]
    assert len(life) == 1 and life[0]["date"] == "2026-12-10T00:00:00+00:00" and life[0]["post_clicks"] == 7
    assert life[0]["post_video_ad_break_ad_impressions"] == 7  # answered as total_video_ad_break_ad_impressions
    types = {r["type"]: (r["post_clicks_by_type"], r["post_reactions_by_type_total"]) for r in rows["lifetime_post_metrics_by_type"] if r["post_id"] == "111_1"}
    assert types == {"link clicks": (6, None), "photo view": (1, None), "like": (None, 5), "love": (None, 2)}
    intervals = {r["video_interval"]: r["post_video_retention_graph"] for r in rows["lifetime_post_metrics_by_video_interval"] if r["post_id"] == "111_1"}
    assert intervals == {0: 1.0, 1: 0.5}
    followers = {r["is_from_followers"]: r["post_media_view"] for r in rows["lifetime_post_metrics_by_followers"] if r["post_id"] == "111_1"}
    assert followers == {True: 2, False: 5}
    # Daily post insights: from the post's creation day.
    assert {r["date"] for r in rows["daily_post_metrics_total"] if r["post_id"] == "111_1"} == {"2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"}
    # Reels: insights from /video_insights, after one throttled answer (retried).
    reel_rows = {r["type"]: r for r in rows["lifetime_reel_metrics_by_type"] if r["reel_id"] == "111_9r"}
    assert reel_rows["SHARE"]["post_video_social_actions"] == 1 and reel_rows["REACTION_LIKE"]["post_video_likes_by_reaction_type"] == 3

    # One request per post per (period, breakdown), not one per table.
    post_calls = [(p, q.get("period"), q.get("breakdown")) for p, q in fake.calls if p == "111_1/insights"]
    assert len(post_calls) == len(set(post_calls)) == 4
    # Tokens never in a call's path; every insights call has the Page's token.
    assert all("token" not in p for p, _ in fake.calls)


def test_daily_page_bookmark_and_lookback(fake: FakeGraph, capsys: pytest.CaptureFixture[str]) -> None:
    state = {"bookmarks": {"daily_page_metrics_total": {"partitions": [{"context": {"page_id": "111"}, "replication_key": "date", "replication_key_value": "2026-12-09T00:00:00+00:00"}]}}}
    run(capsys, {**CONFIG, "page_ids": "111"}, state)
    windows = {(q.get("since"), q.get("until")) for p, q in fake.calls if p == "111/insights" and not q.get("breakdown")}
    # daily_page_metrics_total: the bookmark day less 3 (lookback) to today; the others from start_date.
    assert ("2026-12-06", "2026-12-11") in windows and ("2026-12-01", "2026-12-11") in windows


def test_post_window_after_first_sync(fake: FakeGraph, capsys: pytest.CaptureFixture[str]) -> None:
    state = {"bookmarks": {"post_history": {"partitions": [{"context": {"page_id": "111"}, "replication_key": "created_time", "replication_key_value": "2026-12-08T10:00:00+00:00"}]}}}
    run(capsys, {**CONFIG, "page_ids": "111", "post_lookback_days": 2}, state)
    assert [q["since"] for p, q in fake.calls if p == "111/posts" and "after" not in q] == ["2026-12-06"]


def test_a_page_the_sign_in_no_longer_reaches_stops_the_run(fake: FakeGraph, monkeypatch: pytest.MonkeyPatch) -> None:
    def gone(url: str, params: dict | None, timeout: int) -> Response:
        if "me/accounts" in url:
            return Response(200, {"data": []})
        return err(100, "(#100) Object with ID '222' does not exist, cannot be loaded due to missing permissions")

    monkeypatch.setattr(fake, "get", gone)
    tap = TapFacebookPages(config=CONFIG, state={})
    with pytest.raises(AccessLost) as exc:
        tap.sync_all()
    assert ACCESS_LOST_MARKER in str(exc.value) and "page=111" in str(exc.value)


def test_breakdowns_in_the_total_value_shape() -> None:
    src = Source(GraphClient(session=object()), CONFIG, {}, today=TODAY)
    entry = {
        "name": "page_media_view",
        "period": "day",
        "values": [{"end_time": "2026-12-02T08:00:00+0000", "value": 9}],
        "total_value": {"breakdowns": [{"dimension_keys": ["is_from_ads"], "results": [{"dimension_values": ["1"], "value": 4}, {"dimension_values": ["0"], "value": 5}]}]},
    }
    rows = src.table_rows("daily_page_metrics_by_paid_organic", "111", "111", [entry], lifetime=False)
    assert {r["is_from_ads"]: r["page_media_view"] for r in rows} == {True: 4, False: 5}


def test_graph_errors_name_the_path_never_the_token() -> None:
    class S:
        def get(self, url: str, params: dict | None, timeout: int) -> Response:
            return err(190, "Error validating access token", 400)

    with pytest.raises(GraphError) as exc:
        GraphClient(session=S(), sleep=lambda s: None).get("111/insights", {"metric": "x"}, "secret-token")
    assert "secret-token" not in str(exc.value) and "/v26.0/111/insights" in str(exc.value)


def test_insight_tables_have_metrics() -> None:
    for table, (level, period, metrics, bcol, bparam, _) in INSIGHT_TABLES.items():
        assert level in ("page", "post", "reel") and period in ("day", "lifetime") and metrics, table
        assert bparam is None or bcol, table
