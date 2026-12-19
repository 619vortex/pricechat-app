"""Operations monitoring fixes (2026-12-04).

1. The News Desk GPU monitor said "no News Desk GPU worker has checked in" while the PC claimed every few seconds: the Brand Manager
   and Short Market workers share the same worker token (one BmWorker row) and replaced BmWorker.info on every claim, wiping the
   "newsdesk" key. Now those claims keep the News Desk keys, and the monitor judges the News Desk worker's own check-in time.
2. The nightly backup retries a dropped upload in the same run (a wrong secret still fails at once).
3. The Telegram silence monitor alerts after 5 h of daytime silence (06:00-22:00 UTC), not 12 h, and holds while publishing is held.
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.db.base import utcnow
from app.db.session import SessionLocal
from app.models.brand_manager import BmWorker
from app.models.newsdesk import NdSettings, NdTelegramPost, NdTelegramSettings
from app.newsdesk import render_queue
from app.services import db_backup
from tests.test_audit_ops import _monitor, _sched
from tests.test_brand_manager import _worker

ND = "/api/newsdesk-worker/claim"
NOON = datetime(2026, 11, 22, 8, 0, tzinfo=timezone.utc)  # 12:00 Dubai: the GPU monitor's daytime


# --- 1. GPU monitor ---------------------------------------------------------------------------------------------------------


def test_brand_manager_and_short_market_claims_no_longer_hide_the_news_desk_worker(client: TestClient) -> None:
    h = _worker(client)
    assert client.post(ND, json={"info": {"gpu": "RTX 5090", "model": "klein"}}, headers=h).status_code == 204
    # the other two workers on the same PC, same token, poll right after (they used to replace info wholesale)
    assert client.post("/api/brand-manager/worker/claim", json={"info": {"version": "1.4.0", "gpu": "RTX 5090"}}, headers=h).status_code == 204
    assert client.post("/api/short-market/worker/claim", json={"info": {"version": "1.4.0"}}, headers=h).status_code == 204
    with SessionLocal() as db:
        w = db.query(BmWorker).one()
        assert w.info["version"] == "1.4.0"  # the other workers' info is still recorded
        assert w.info["newsdesk"]["model"] == "klein" and render_queue.SEEN_KEY in w.info
        assert render_queue.online(db, utcnow())
        assert render_queue.health(db)["online"] is True
    m = _monitor(_sched(), "gpu_worker", utcnow())
    assert m["status"] == "ok", m


def test_the_monitor_judges_the_news_desk_worker_s_own_check_ins() -> None:
    # the Brand Manager worker keeps last_seen_at fresh, but the News Desk GPU worker itself stopped 3 h ago: that must alert
    with SessionLocal() as db:
        db.add(BmWorker(name="pc", token_hash="h" * 64, enabled=True, last_seen_at=NOON - timedelta(minutes=1),
                        info={"version": "1.4.0", "newsdesk": {"model": "klein"},
                              render_queue.SEEN_KEY: (NOON - timedelta(hours=3)).isoformat()}))
        db.commit()
        assert not render_queue.online(db, NOON)
    m = _monitor(_sched(), "gpu_worker", NOON)
    assert m["status"] == "alert" and "3.0 h ago" in m["detail"], m


def test_an_empty_info_claim_still_counts_as_a_news_desk_check_in() -> None:
    with SessionLocal() as db:
        w = BmWorker(name="pc", token_hash="h" * 64, enabled=True, info={})
        db.add(w)
        db.commit()
        render_queue.claim(db, w, None, NOON)
        assert render_queue.is_newsdesk(w) and render_queue.seen_at(w) == NOON
        assert render_queue.online(db, NOON + timedelta(minutes=1))


def test_keep_newsdesk_only_keeps_the_news_desk_keys() -> None:
    old = {"version": "1.3.0", "newsdesk": {"model": "klein"}, render_queue.SEEN_KEY: "2026-12-04T10:00:00+00:00"}
    assert render_queue.keep_newsdesk(old, {"version": "1.4.0"}) == {
        "version": "1.4.0", "newsdesk": {"model": "klein"}, render_queue.SEEN_KEY: "2026-12-04T10:00:00+00:00"}
    assert render_queue.keep_newsdesk(None, {"version": "1.4.0"}) == {"version": "1.4.0"}


# --- 2. backup upload retry -------------------------------------------------------------------------------------------------


class S3:
    def __init__(self, fail: list[Exception]) -> None:
        self.fail, self.objects, self.calls = list(fail), {}, 0

    def upload_fileobj(self, body: Any, bucket: str, key: str, ExtraArgs: Any = None) -> None:  # noqa: N803 - boto3's names
        self.calls += 1
        data = body.read(1 << 20)  # part of the stream, then the connection drops
        if self.fail:
            raise self.fail.pop(0)
        while chunk := body.read(1 << 20):
            data += chunk
        self.objects[key] = data

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:  # noqa: N803
        return {"ContentLength": len(self.objects[Key])}

    def list_objects_v2(self, Bucket: str, Prefix: str) -> dict[str, Any]:  # noqa: N803
        return {"Contents": [{"Key": k} for k in self.objects]}

    def delete_object(self, Bucket: str, Key: str) -> None:  # noqa: N803
        self.objects.pop(Key, None)


def _err(code: str, status: int) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "x"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "UploadPart")


def _live_db(tmp_path: Path) -> str:
    path = str(tmp_path / "live.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (x TEXT)")
    con.executemany("INSERT INTO t VALUES (?)", [("row %d" % i * 50,) for i in range(20000)])
    con.commit()
    con.close()
    return path


def test_a_dropped_upload_is_retried_in_the_same_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s3 = S3([EndpointConnectionError(endpoint_url="https://bucket.test"), _err("SlowDown", 503)])
    monkeypatch.setattr(db_backup, "_client", lambda settings: s3)
    monkeypatch.setattr(db_backup.time, "sleep", lambda s: None)
    out = db_backup.run(Settings(portfolio_bucket="bucket"), _live_db(tmp_path), NOON)
    assert s3.calls == 3 and list(s3.objects) == [out["key"]]
    import gzip

    restored = tmp_path / "restored.db"
    restored.write_bytes(gzip.decompress(s3.objects[out["key"]]))  # the retried object is a whole, sound copy
    con = sqlite3.connect(restored)
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 20000
    con.close()


def test_a_wrong_secret_fails_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s3 = S3([_err("SignatureDoesNotMatch", 403)])
    monkeypatch.setattr(db_backup, "_client", lambda settings: s3)
    monkeypatch.setattr(db_backup.time, "sleep", lambda s: None)
    with pytest.raises(ClientError):
        db_backup.run(Settings(portfolio_bucket="bucket"), _live_db(tmp_path), NOON)
    assert s3.calls == 1


def test_the_upload_gives_up_after_its_tries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s3 = S3([_err("InternalError", 500)] * db_backup.UPLOAD_TRIES)
    monkeypatch.setattr(db_backup, "_client", lambda settings: s3)
    monkeypatch.setattr(db_backup.time, "sleep", lambda s: None)
    with pytest.raises(ClientError):
        db_backup.run(Settings(portfolio_bucket="bucket"), _live_db(tmp_path), NOON)
    assert s3.calls == db_backup.UPLOAD_TRIES


# --- 3. Telegram silence: 5 h of daytime ------------------------------------------------------------------------------------


def _delivered(at: datetime) -> None:
    with SessionLocal() as db:
        db.add(NdTelegramPost(story_link=f"https://a.test/{at.timestamp()}", title="t", headline="h", text="x", source="Test",
                              status="delivered", delivered_at=at))
        db.commit()


def test_telegram_silence_alerts_after_5h_of_daytime() -> None:
    s = _sched("newsdesk.telegram")
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    _delivered(day + timedelta(hours=9))  # 09:00 UTC
    assert _monitor(s, "newsdesk_telegram", day + timedelta(hours=13, minutes=55))["status"] == "ok"  # 4 h 55 min
    m = _monitor(s, "newsdesk_telegram", day + timedelta(hours=14, minutes=5))
    assert m["status"] == "alert" and "5 h of daytime" in m["alert"]
    assert _monitor(s, "newsdesk_telegram", day + timedelta(hours=23))["status"] == "hold"  # night


def test_a_quiet_night_does_not_count() -> None:
    s = _sched("newsdesk.telegram")
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    _delivered(day - timedelta(hours=3))  # 21:00 UTC the day before
    assert _monitor(s, "newsdesk_telegram", day + timedelta(hours=6, minutes=30))["status"] == "ok"  # 30 min of daytime
    assert _monitor(s, "newsdesk_telegram", day + timedelta(hours=11, minutes=1))["status"] == "alert"  # 5 h since 06:00


def test_telegram_silence_holds_while_publishing_is_held() -> None:
    s = _sched("newsdesk.telegram")
    day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    _delivered(day - timedelta(hours=3))
    late = day + timedelta(hours=15)
    assert _monitor(s, "newsdesk_telegram", late)["status"] == "alert"
    with SessionLocal() as db:
        db.add(NdTelegramSettings(id=1, enabled=True, state={"paused_until": (late + timedelta(minutes=30)).isoformat()}))
        db.commit()
    assert _monitor(s, "newsdesk_telegram", late)["status"] == "hold"  # the lane paused itself after a send problem
    with SessionLocal() as db:
        db.add(NdSettings(id=1, kill_switch=True))
        db.commit()
    assert _monitor(s, "newsdesk_telegram", late)["status"] == "off"  # emergency stop: nothing may be published
