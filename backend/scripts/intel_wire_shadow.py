"""The fast wire on live data, in shadow: finds go to a local SQLite file and PNGs under --out. It has no bot, no channel and no publishing code,
and it never reads the app's database.

    python scripts/intel_wire_shadow.py --out DIR [--minutes 120] [--back 36] [--model qwen3.8:27b | --no-model] [--lease-client DIR]

Each minute: liquidations. Every 2 minutes: market lines and the board. Every 5: official feeds. Every 15: records. Every 30: SEC filings. Every six hours: official fixings and the US close. --back is how many hours of official news the first pass looks at.

The caption model runs on this machine only, under one GPU broker lease per batch of documents, and is unloaded as the lease ends."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

UA = "research-client/1.0"
OLLAMA = os.environ.get("OLLAMA", "http://127.0.0.1:11434")


def asker(model: str) -> Any:
    import httpx

    def ask(system: str, user: str, schema: dict[str, Any]) -> Any:
        r = httpx.post(f"{OLLAMA}/api/chat", timeout=180, json={"model": model, "stream": False, "think": False, "format": schema, "keep_alive": "60s",
                       "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 400}, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return json.loads(r.json()["message"]["content"])

    return ask


@contextlib.contextmanager
def gpu(client_dir: str, model: str) -> Any:
    """The model, only while the broker grants the GPU; None when it doesn't (the owner is using it): the documents wait for the next pass."""
    import httpx

    sys.path.insert(0, client_dir)
    import gpu_lease_client as glc

    try:
        lease = glc.lease("batch", mem_mb=24000, kind="intel.shadow", timeout=120, label="pricechat-wire-captions")
        held = lease.__enter__()
    except Exception as e:  # noqa: BLE001
        logging.warning("wire: no GPU now: %s", e)
        yield None
        return
    try:
        held.start_renewing()
        yield asker(model)
    finally:
        with contextlib.suppress(Exception):
            httpx.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=20)
        lease.__exit__(None, None, None)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--minutes", type=float, default=0, help="0 = one pass")
    ap.add_argument("--back", type=float, default=36)
    ap.add_argument("--model", default="qwen3.8:27b")
    ap.add_argument("--no-model", action="store_true")
    ap.add_argument("--lease-client", default=str(Path.home() / "vortex" / "robot-brain-lab"))
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("app.intel.wire").setLevel(logging.INFO)

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.growth import primary
    from app.intel import liquidations as LQ
    from app.intel import markets as MK
    from app.intel import official as OF
    from app.intel import tools_adapter as TA
    from app.intel import wire as W
    from app.db.base import Base
    from app.models.investigations import InvCase, InvDraft
    from app.newsdesk import photos

    photos.UA = {"User-Agent": UA}  # a research run never names the project to an outside service
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    eng = create_engine(f"sqlite:///{(out / 'wire.db').as_posix()}", connect_args={"timeout": 30})
    Base.metadata.create_all(eng, tables=[InvCase.__table__, InvDraft.__table__])
    fetch, live = (primary.Fetch(ua=UA, timeout=25, on_result=lambda *_a, **_k: None) for _ in range(2))  # one client for documents, one for markets

    def make_router() -> Any:
        f = primary.Fetch(ua=UA, timeout=25, on_result=lambda *_a, **_k: None)
        r = MK.Router(f)
        r.photo = TA.Ctx(f).photo  # type: ignore[attr-defined]
        return r

    start = datetime.now(timezone.utc)
    tape = LQ.Tape(live, now=start, back=timedelta(minutes=62))
    seen_path, left_path = out / "seen.json", out / "left_out.jsonl"
    seen: set[str] = set(json.loads(seen_path.read_text())) if seen_path.exists() else set()
    every = {"liquidations": 60, "market": 120, "official": 300, "records": 900, "filings": 1800, "daily": 21600}

    def run(name: str, router: Any, now: datetime, first: bool) -> list[dict[str, Any]]:
        if name == "liquidations":
            tape.poll(now)
            return W.liquidation_finds(tape, now)
        if name == "market":
            return W.market_finds(router, now) + W.board_finds(router, router.snapshot(), now)
        if name == "records":
            return W.record_finds(router, now)
        if name == "filings":
            return W.filing_finds(fetch, now, back=timedelta(hours=a.back if first else 6))
        if name == "daily":
            return W.official_record_finds(fetch, now) + W.us_close_find(router, now)
        back = timedelta(hours=a.back if first else 12)
        if a.no_model:
            got, left, errors = W.official_finds(fetch, now, None, back=back, seen=seen)
        else:
            waiting, errors = OF.poll(fetch, now, back=back, seen=seen)
            if not waiting:
                return []
            with gpu(a.lease_client, a.model) as ask:
                if ask is None:
                    return []
                got, left, errors = W.official_finds(fetch, now, ask, back=back, seen=seen)
        seen_path.write_text(json.dumps(sorted(seen)))
        with left_path.open("a") as fh:
            fh.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in left)
        if errors:
            logging.warning("wire: feeds unread: %s", errors)
        return got

    def lanes(names: tuple[str, ...], router: Any, status: bool) -> None:
        first, due = True, {}
        with Session(eng) as db:
            while True:
                for name in names:
                    if time.monotonic() < due.get(name, 0):
                        continue
                    due[name] = time.monotonic() + every[name]
                    now = datetime.now(timezone.utc)
                    try:
                        finds = run(name, router, now, first)
                    except Exception as e:  # noqa: BLE001 - one lane failing never stops the others
                        logging.warning("wire: %s failed: %s: %s", name, type(e).__name__, e)
                        continue
                    for f in finds:
                        try:
                            d = W.store(db, f, router, datetime.now(timezone.utc))
                        except Exception as e:  # noqa: BLE001
                            db.rollback()
                            logging.warning("wire: %s not stored: %s: %s", f["key"], type(e).__name__, e)
                            continue
                        if d is not None:
                            print(f"{now:%H:%M:%S} {d.chart_meta['label'] or '-':9} {d.chart_meta['kind']:12} {d.licence:11} {d.headline}", flush=True)
                first = False
                if status:
                    (out / "status.json").write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "started": start.isoformat(), "venues": router.status(),
                                                                 "liquidations": tape.errors, "hour": {c: {k: v for k, v in tape.hour(c, datetime.now(timezone.utc)).items() if k != "bars"}
                                                                                                       for c in LQ.COINS}}, indent=1, default=str))
                if datetime.now(timezone.utc) - start >= timedelta(minutes=a.minutes):
                    return
                time.sleep(max(1.0, min(due.values()) - time.monotonic()))

    slow = threading.Thread(target=lanes, args=(("official", "daily", "filings"), make_router(), False))  # reading documents must never hold up the markets
    slow.start()
    lanes(("liquidations", "market", "records"), make_router(), True)
    slow.join()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
