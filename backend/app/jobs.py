"""Background jobs: Telegram ingestion and the community intelligence pipeline.

    telegram.ingest ─▶ community.process ─▶ community.topics ─▶ summaries ─▶ memories / opportunities

Each job is independent and idempotent: it works on whatever the previous stage
produced, so a failure in one stage never corrupts another, and every stage can
be re-run safely.
"""

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import func, select

from app.community.extraction import extract_memories
from app.services.usage import bump as usage_bump
from app.community.merging import suggest_merges
from app.community.ranking import rank_opportunities
from app.connectors.state import get_connector_state
from app.connectors.x.errors import XAuthError
from app.db.base import utcnow
from app.models.enums import ActivityLevel, Platform
from app.security.credentials import x_credentials
from app.services.agent_service import build_retriever
from app.social.approvals import expire_pending
from app.social.cross_signals import detect_cross_signals
from app.social.x_ingest import ingest_x
from app.analytics.snapshots import TELEGRAM_SNAPSHOT_SECONDS
from app.social.x_opportunities import detect_x_opportunities
from app.community.opportunities import detect_opportunities
from app.community.processing import process_pending
from app.community.questions import canonicalise_questions, refresh_question_stats
from app.community.summaries import run_daily_summaries, run_recent_summaries
from app.community.topics import name_topics, refresh_topic_stats
from app.community.tuning import CommunityTuning
from app.knowledge.service import KnowledgeService
from app.models.community import CommunityTopic
from app.models.enums import TopicStatus
from app.models.telegram import TelegramMessage, TelegramSource
from app.scheduler.scheduler import JobContext, JobSkipped, JobSpec
from app.services.activity import ActivityLogger
from app.services.agent_service import get_agent_config
from app.services.runtime import AppRuntime
from app.telegram.errors import TelegramError
from app.models.members import LinkedIdentity
from app.telegram.ingestion import TelegramIngestor, get_bot_state
from app.telegram.service import make_client, record_error, record_recovery

logger = logging.getLogger(__name__)


def _active_topic_ids(db) -> set[int]:  # type: ignore[no-untyped-def]
    return set(db.scalars(select(CommunityTopic.id).where(CommunityTopic.status == TopicStatus.ACTIVE)))


_STATUS_SAID: list[str] = []  # the last "terminal status" line logged by newsdesk.daily_report


def build_jobs(runtime: AppRuntime) -> list[JobSpec]:
    s = runtime.settings
    tuning = CommunityTuning.from_settings(s)

    def then(job: str, delay: int = 5) -> None:
        """Chain the pipeline: new output from one stage brings the next stage forward."""
        if runtime.scheduler is not None:
            runtime.scheduler.request_run(job, delay)

    async def telegram_ingest(ctx: JobContext) -> dict[str, Any]:
        """Bot mode (updates) and/or account mode (authorised groups via the user session)."""
        from app.telegram import account_service

        db = ctx.db
        bot_on = s.telegram_configured
        account_on = account_service.has_session(s) and account_service.configured(db, s)
        if not bot_on and not account_on:
            raise JobSkipped("Telegram is not configured (Community › Connection: add a bot token or log in with a Telegram account)")
        out: dict[str, Any] = {}
        stored = edited = 0
        if bot_on:
            was_error = get_bot_state(db).status == "error"
            client = make_client(s, runtime.telegram.transport)
            try:
                report = await TelegramIngestor(db, client, runtime.telegram).sync(long_poll_seconds=s.telegram_long_poll_seconds,
                                                                                 listen_seconds=s.telegram_listen_seconds)
            except TelegramError as exc:
                record_error(db, exc)
                runtime.telegram.set_status("error", str(exc))
                raise
            finally:
                await client.aclose()
            state = get_bot_state(db)
            runtime.telegram.set_status("connected", "", state.bot_username)
            record_recovery(db, was_error, report.stored)
            usage_bump("telegram", "bot")
            out = report.as_dict()
            stored, edited = report.stored, report.edited
        if account_on:
            acc_report = await account_service.sync(db, s, runtime.telegram_account)
            out["account"] = acc_report.as_dict()
            stored += acc_report.stored
            edited += acc_report.edited
            out["stored"] = stored  # bot + account
        runtime.telegram.authorised_chats = int(
            db.scalar(select(func.count()).select_from(TelegramSource).where(TelegramSource.enabled.is_(True))) or 0
        )
        if stored or edited:
            then("community.process")
        if stored and db.scalar(select(LinkedIdentity.id).where(LinkedIdentity.platform == "telegram").limit(1)):
            then("members.verify", 3)  # a linked member may have just taken part: missions + XP update within seconds
        if bot_on and s.telegram_listen_seconds:
            then("telegram.ingest", 1)  # always on: the next listen starts about a second after this one (own lane, AR-3 / TG-2)
        return out

    async def community_process(ctx: JobContext) -> dict[str, Any]:
        db = ctx.db
        pending = db.scalar(select(func.count()).select_from(TelegramMessage).where(TelegramMessage.processed_at.is_(None)))
        if not pending:
            return {"processed": 0}
        embedder = runtime.embedder
        if s.community_embedder == "pc":  # 2026-11-30: Community Radar on the PC AI worker, after every other job
            from app.community.pc_embedder import PcEmbeddingsPending, PcQueueEmbedder

            embedder = PcQueueEmbedder(db, s)
            try:
                report = await process_pending(db, runtime.router(db), embedder, tuning)
            except PcEmbeddingsPending as e:
                db.rollback()  # the batch stays unprocessed and is tried again once the PC has answered
                raise JobSkipped(str(e)) from None
            from app.community.pc_embedder import forget

            if embedder.answered:  # the vectors are saved with the messages: the ~17 KB jobs that carried them aren't needed any more
                forget(db, embedder.answered)
                db.commit()
        else:
            report = await process_pending(db, runtime.router(db), embedder, tuning)
        if report.notes and report.classifier == "rules":
            ActivityLogger(db).log("community_processing_degraded", report.notes[0])
        if report.processed:
            then("community.topics", 10)
            then("community.process", 5)  # more may be waiting (batches of 200)
        return report.as_dict()

    async def community_topics(ctx: JobContext) -> dict[str, Any]:
        db = ctx.db
        active_before = _active_topic_ids(db)
        topics = refresh_topic_stats(db, tuning, ctx.now)
        questions = refresh_question_stats(db)
        db.commit()  # statistics are saved even if naming below fails
        router = runtime.router(db)
        from app.providers.errors import ProviderError

        try:
            named = await name_topics(db, router)
            worded = await canonicalise_questions(db, router)
        except ProviderError as e:  # 2026-11-30: no chat model in production: topics keep their keyword names, the statistics stand
            db.rollback()
            named, worded = 0, 0
            logger.info("community topics: naming skipped (%s)", type(e).__name__)
        db.commit()
        newly_active = len(_active_topic_ids(db) - active_before)
        if newly_active or named or worded:
            then("content.opportunities", 30)
            then("topic.merges", 60)
        return {"topics": topics, "questions": questions, "named": named, "questions_reworded": worded, "newly_active": newly_active}

    async def summary_recent(ctx: JobContext) -> dict[str, Any]:
        made = await run_recent_summaries(ctx.db, runtime.router(ctx.db), tuning, s.community_summary_min_messages, ctx.now)
        if made:
            then("community.memories", 15)
        for summary in made:
            ActivityLogger(ctx.db).log(
                "community_summary", f"New community summary: {summary.headline} ({summary.message_count} messages, {summary.model})",
                details={"summary_id": summary.id, "kind": summary.kind.value, "model": summary.model},
            )
        return {"summaries": len(made)}

    async def summary_daily(ctx: JobContext) -> dict[str, Any]:
        made = await run_daily_summaries(ctx.db, runtime.router(ctx.db), tuning, ctx.now)
        if made:
            then("community.memories", 15)
        for summary in made:
            ActivityLogger(ctx.db).log(
                "community_summary", f"Daily community summary: {summary.headline} ({summary.message_count} messages, {summary.model})",
                details={"summary_id": summary.id, "kind": summary.kind.value, "model": summary.model},
            )
        return {"summaries": len(made)}

    async def memories(ctx: JobContext) -> dict[str, Any]:
        agent_id = get_agent_config(ctx.db).id
        report = await extract_memories(ctx.db, runtime.router(ctx.db), agent_id, runtime.embedder)
        if report.created:
            ActivityLogger(ctx.db, agent_id).log(
                "community_memories_proposed",
                f"Learned {report.created} candidate community memor{'y' if report.created == 1 else 'ies'} from Telegram. "
                "They are pending your review in Knowledge › Community brain.",
                details={"memory_ids": report.memory_ids, "duplicates_skipped": report.duplicates},
            )
        return {"summaries": report.summaries, "created": report.created, "duplicates": report.duplicates}

    async def opportunities(ctx: JobContext) -> dict[str, Any]:
        agent_id = get_agent_config(ctx.db).id
        report = await detect_opportunities(ctx.db, runtime.router(ctx.db), agent_id, tuning, now=ctx.now)
        if report.created:
            then("opportunities.rank", 5)
            ActivityLogger(ctx.db, agent_id).log(
                "content_opportunities_detected",
                f"Found {report.created} new content opportunit{'y' if report.created == 1 else 'ies'} in community discussion (ideas only, nothing published)",
                details={"opportunity_ids": report.ids},
            )
        return {"evaluated": report.evaluated, "created": report.created, "set_aside": report.skipped}

    async def reindex(ctx: JobContext) -> dict[str, Any]:
        if runtime.embedder is None:
            raise JobSkipped("No embedding provider configured")
        count = await KnowledgeService(ctx.db, get_agent_config(ctx.db).id, runtime.embedder).reindex()
        return {"indexed": count}

    async def tradingos_scan(ctx: JobContext) -> dict[str, Any]:
        """Trading OS: scan the top Hyperliquid markets with the deterministic rules (most runs end in NO TRADE)."""
        import asyncio

        from app.tradingos import market, signals

        out = await asyncio.to_thread(signals.scan, ctx.db, market.data())
        snaps = await asyncio.to_thread(_brain_cycle, ctx.db)
        return {"checked": out["checked"], "created": out["created"], "skipped": out.get("skipped"), "no_trade": len(out["no_trade"]), **snaps}

    def _brain_cycle(db: Any) -> dict[str, Any]:
        """Kiwi Brain: a market observation for the headline markets each scan (real Hyperliquid numbers with their sources and
        timestamps), then retention. A failed read is recorded as such, never filled in."""
        from app.tradingos import brain, market

        logged = 0
        for coin in ("BTC", "ETH"):
            try:
                snap = brain.market_snapshot(market.data(), coin, "1h")
            except Exception as e:  # noqa: BLE001
                brain.log(db, "system", f"{coin} market data unavailable: {type(e).__name__}", coin=coin, source="hyperliquid:info",
                          data={"error": str(e)[:200]})
                continue
            i, mk = snap["indicators"], snap["market"]
            title = (f"{coin} market data updated · {mk['mark']:g}" + (f" · RSI {i['rsi14']:.1f}" if i["rsi14"] is not None else "")
                     + (f" · trend {i['trend']}" if i["trend"] else "") + (" · STALE" if snap["stale"] else ""))
            brain.log(db, "market", title, coin=coin, source=snap["candles"]["source"], source_at=snap["candles"]["at"],
                      data=brain.jsonable(snap))
            logged += 1
        db.commit()
        pruned = brain.prune(db)
        return {"brain_snapshots": logged, "brain_pruned": pruned}

    async def tradingos_kitchen(ctx: JobContext) -> dict[str, Any]:
        """Kiwi Kitchen: the 15m / 30m strategy's state machine for its markets (closed candles; most runs change nothing)."""
        import asyncio

        from app.tradingos import kitchen, market

        return await asyncio.to_thread(kitchen.tick, ctx.db, market.data())

    async def tradingos_oi(ctx: JobContext) -> dict[str, Any]:
        """Open-interest history: Hyperliquid keeps none, so record the top markets' OI and funding every 15 minutes."""
        import asyncio

        from app.tradingos import market, oi

        return await asyncio.to_thread(oi.record, ctx.db, market.data())

    async def tradingos_structure(ctx: JobContext) -> dict[str, Any]:
        """Market structure record: binned order books (liquidity heatmaps) and OKX's reported liquidations, every 2 minutes."""
        import asyncio

        from app.tradingos import market, structure

        return await asyncio.to_thread(structure.record, ctx.db, structure.HEATMAP_COINS, None, market.data())

    async def tradingos_shadow(ctx: JobContext) -> dict[str, Any]:
        """Shadow trading: replay every finished kitchen decision (taken, rejected or shadow) on the candles that followed."""
        import asyncio

        from app.tradingos import decisions, market

        return await asyncio.to_thread(decisions.resolve, ctx.db, market.data())

    async def tradingos_riskteam(ctx: JobContext) -> dict[str, Any]:
        """Kiwi Risk Team: the AI Chief Risk Officer's memo on each reviewed kitchen setup (the desks already decided)."""
        from app.tradingos import riskteam

        return await riskteam.write_memos(ctx.db, runtime.router(ctx.db))

    async def tradingos_ideas(ctx: JobContext) -> dict[str, Any]:
        """/signal track record: grade the plans /signal showed on the candles that followed (record.py)."""
        import asyncio

        from app.tradingos import market, record, signalcard

        md = market.data()
        out = await asyncio.to_thread(record.grade_all, ctx.db, md)
        return {**out, "wait_cards": await asyncio.to_thread(signalcard.grade_all, ctx.db, md)}

    async def tradingos_brief(ctx: JobContext) -> dict[str, Any]:
        """The daily brief in the signal group, once a day at the configured UTC hour (bot.daily_brief)."""
        from app.tradingos import bot

        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return {"brief": await bot.daily_brief(ctx.db, client)}
        finally:
            await client.aclose()

    _kiwis_shown: dict[int, int] = {}  # signal id -> the entry count its Telegram card shows

    async def tradingos_alerts(ctx: JobContext) -> dict[str, Any]:
        """Price alerts (/alert, the /signal "Alert me at entry" button): one markets read, crossed alerts fire once by DM."""
        from app.telegram.service import make_client
        from app.tradingos import alerts, market

        if not s.telegram_configured:
            return {"skipped": "telegram not configured"}
        client = make_client(s, runtime.telegram.transport)
        try:
            return await alerts.check(ctx.db, client, market.data())
        finally:
            await client.aclose()

    async def tradingos_track(ctx: JobContext) -> dict[str, Any]:
        """Trading OS: follow open signals on real 1-minute candles, publish approved ones (auto-publish), update cards."""
        import asyncio

        from sqlalchemy import select

        from app.models.tradingos import TsSignal
        from app.telegram.service import make_client
        from app.tradingos import bot, market, signals

        changed = await asyncio.to_thread(signals.track, ctx.db, market.data())
        st = signals.settings(ctx.db)
        to_publish = [] if st.paused else list(ctx.db.scalars(select(TsSignal).where(TsSignal.status == "WAITING", TsSignal.tg_message_id.is_(None))))
        published = 0
        if s.telegram_configured and not bot._menu_set:  # the "/" command menu, once per process
            menu_client = make_client(s, runtime.telegram.transport)
            try:
                await bot.ensure_menu(menu_client, ctx.db)  # per group: @thepricechat, GUMMY's and BAKED's (2026-12-08)
            except Exception:  # noqa: BLE001 - cosmetic; retried next run
                pass
            finally:
                await menu_client.aclose()
        if (changed or to_publish) and s.telegram_configured:
            client = make_client(s, runtime.telegram.transport)
            try:
                for sig in to_publish:
                    try:
                        await bot.publish(ctx.db, client, sig, "auto-publish")
                        published += 1
                    except Exception:  # noqa: BLE001 - recorded on the signal (tg_error); the next run retries
                        continue
                for sig in changed:
                    await bot.refresh(ctx.db, client, sig)
                    await bot.announce(ctx.db, client, sig, signals.BEFORE.pop(sig.id, ""))  # the open / close notification
            finally:
                await client.aclose()
        ex = await asyncio.to_thread(_trade_cycle, ctx.db)
        if s.telegram_configured:  # ORDER UP / KIWI FINISHED COOKING, privately, once per position change
            client = make_client(s, runtime.telegram.transport)
            try:
                ex["unprotected"] = await bot.announce_unprotected(ctx.db, client)  # no stop-loss: the member and the owner are told
                ex["announced"] = await bot.announce_positions(ctx.db, client)
                ex["skips_told"] = await bot.announce_skips(ctx.db, client)  # AUTO didn't take a signal: the member hears why
            finally:
                await client.aclose()
        # "👥 N Kiwis in" on the cards: redraw an open card whenever its entry count changed (website, Telegram or AUTO entries)
        if s.telegram_configured:
            moved = []
            for sig in ctx.db.scalars(select(TsSignal).where(TsSignal.status.in_(signals.OPEN), TsSignal.tg_message_id.is_not(None))):
                n = signals.participation(ctx.db, sig).get("enter", 0)
                if _kiwis_shown.get(sig.id) != n:
                    _kiwis_shown[sig.id] = n
                    moved.append(sig)
            if moved:
                client = make_client(s, runtime.telegram.transport)
                try:
                    for sig in moved:
                        await bot.refresh(ctx.db, client, sig)
                finally:
                    await client.aclose()
        return {"changed": [f"#{x.number:03d} {x.status}" for x in changed], "published": published, **ex}

    def _trade_cycle(db: Any) -> dict[str, Any]:
        """Execution upkeep: AUTO entries on open published signals (once per signal per account, within each member's
        preapproved limits), paper positions on real candles, and testnet/live positions reconciled with the exchange."""
        from sqlalchemy import select

        from app.models.trading import TrAccount, TrPosition
        from app.models.tradingos import TsSignal
        from app.tradingos import execution, signals

        auto = 0
        if not signals.settings(db).paused:
            for sig in db.scalars(select(TsSignal).where(TsSignal.status == "ACTIVE", TsSignal.published_at.is_not(None))).all():
                auto += len(execution.run_auto(db, sig))
        paper = execution.track_paper(db)
        reconciled, errors = 0, 0
        ids = {a for (a,) in db.execute(select(TrPosition.account_id).where(TrPosition.status.in_(execution.TO_RECONCILE),
                                                                         TrPosition.mode != "PAPER")).all()}
        for acc in db.scalars(select(TrAccount).where(TrAccount.id.in_(ids))).all() if ids else []:
            try:
                reconciled += execution.reconcile(db, acc)
            except Exception:  # noqa: BLE001 - one account's exchange hiccup must not stop the others; retried next minute
                db.rollback()
                errors += 1
        return {"auto_entries": auto, "paper_tracked": paper, "reconciled": reconciled, "reconcile_errors": errors}

    async def earn_gummy(ctx: JobContext) -> dict[str, Any]:
        """pricechat.live/earn/gummy: one DEX Screener read and one chart point a minute (no data is ever simulated)."""
        from app.earn import gummy_market

        return await gummy_market.tick(ctx.db, ctx.now)

    async def earn_gummy_trades(ctx: JobContext) -> dict[str, Any]:
        from app.earn import gummy_trades

        if not s.gummy_trades_chat.strip() or not s.telegram_configured:
            return {"skipped": "off"}
        client = make_client(s, runtime.telegram.transport)
        try:
            return await gummy_trades.run(ctx.db, client, s)
        finally:
            await client.aclose()

    async def earn_baked(ctx: JobContext) -> dict[str, Any]:
        from app.earn import gummy_market
        from app.gummy_game import characters

        with characters.use("baked"):
            return await gummy_market.tick(ctx.db, ctx.now)

    async def earn_baked_trades(ctx: JobContext) -> dict[str, Any]:
        from app.earn import gummy_trades
        from app.gummy_game import characters

        if not s.baked_trades_chat.strip() or not s.telegram_configured:
            return {"skipped": "off"}
        client = make_client(s, runtime.telegram.transport)
        try:
            with characters.use("baked"):
                return await gummy_trades.run(ctx.db, client, s)
        finally:
            await client.aclose()

    async def baked_life_tick(ctx: JobContext) -> dict[str, Any]:
        from app.gummy_game import characters, preflight
        from app.gummy_game import service as game

        client = make_client(s, runtime.telegram.transport) if s.telegram_configured else None
        try:
            with characters.use("baked"):
                if client is not None:
                    await preflight.ensure(ctx.db, client, s)  # the launch check, kept fresh (live posts nothing until it passes)
                return await game.tick_job(ctx.db, client, s)
        finally:
            if client is not None:
                await client.aclose()

    async def affiliate_snapshot(ctx: JobContext) -> dict[str, Any]:
        """Hyperliquid affiliate wallet: store the current referral numbers (Hyperliquid keeps no history for us)."""
        import asyncio

        from app.tradingbot import affiliate
        from app.tradingos import market

        row = await asyncio.to_thread(affiliate.snapshot, ctx.db, market.data()._post)
        return {"referrals": row.data.get("n_referrals"), "volume": row.data.get("volume"), "rewarded": row.data.get("rewarded_to_us")}

    async def workers_verify(ctx: JobContext) -> dict[str, Any]:
        """Worker System: resolve and verify submitted Telegram invites, refresh engagement counts."""
        from app.telegram.service import make_client
        from app.workers import service as wk

        if not s.telegram_configured:
            return await wk.verify(ctx.db, None)
        tg = make_client(s, runtime.telegram.transport)
        try:
            return await wk.verify(ctx.db, tg)
        finally:
            await tg.aclose()

    specs = [
        JobSpec("workers.verify", "Worker invites: verification", "Verify Telegram invites submitted by workers and count engagement", 300,
                workers_verify, initial_delay_seconds=150, timeout_seconds=600),
        JobSpec("earn.gummy", "GUMMY page: market sampler", "Read GUMMY's live DEX figures and keep one price point a minute (24 h)", 60,
                earn_gummy, initial_delay_seconds=45, timeout_seconds=30),
        JobSpec("earn.gummy_trades", "GUMMY buys and sells: announcements", "Every minute: new GUMMY swaps on Solana (the fee payer paid or "
                "received SOL/USDC for GUMMY) posted in GUMMY_TRADES_CHAT, from GUMMY_TRADES_MIN_USD up, at most 6 a minute. Off while the chat is empty",
                60, earn_gummy_trades, initial_delay_seconds=55, timeout_seconds=55),
        JobSpec("tradingbot.affiliate", "Hyperliquid affiliate snapshot", "Record the referral wallet's referrals, volume and rewards (hourly)", 3600,
                affiliate_snapshot, initial_delay_seconds=120, timeout_seconds=300),
        JobSpec("tradingos.scan", "Trading OS: market scan", "Scan Hyperliquid markets for signals (deterministic rules)", 900, tradingos_scan,
                initial_delay_seconds=90, timeout_seconds=600),
        JobSpec("tradingos.kitchen", "Trading OS: 15-minute Signals (15m / 30m)", "Evaluate the 15m strategy with 30m confirmation and stream its state",
                45, tradingos_kitchen, initial_delay_seconds=75, timeout_seconds=120),
        JobSpec("tradingos.oi", "Trading OS: open-interest history", "Record open interest and funding of the top markets (for charts and /markets weekly)",
                900, tradingos_oi, initial_delay_seconds=45, timeout_seconds=120),
        JobSpec("tradingos.structure", "Trading OS: market structure record",
                "Order-book snapshots for liquidity heatmaps and exchange-reported liquidations (BTC, ETH, SOL)",
                120, tradingos_structure, initial_delay_seconds=50, timeout_seconds=100),
        JobSpec("tradingos.shadow", "Trading OS: shadow outcomes", "What each kitchen decision (taken or rejected) would have done, after costs (hypothetical)",
                300, tradingos_shadow, initial_delay_seconds=120, timeout_seconds=180),
        JobSpec("tradingos.riskteam", "Trading OS: AI Risk Team memos", "The Chief Risk Officer explains each kitchen risk decision (memo only)",
                60, tradingos_riskteam, initial_delay_seconds=100, timeout_seconds=300),
        JobSpec("tradingos.alerts", "Trading OS: price alerts", "Check members' Telegram price alerts against Hyperliquid marks; each fires once, privately",
                60, tradingos_alerts, initial_delay_seconds=70, timeout_seconds=50),
        JobSpec("tradingos.ideas", "Trading OS: /signal track record", "Grade the plans /signal showed on real candles (filled, target, stop, expired)",
                900, tradingos_ideas, initial_delay_seconds=110, timeout_seconds=300),
        JobSpec("tradingos.brief", "Trading OS: daily brief", "Once a day at the set UTC hour: market overview, the most promising setup with its chart and the track record, in the signal group",
                300, tradingos_brief, initial_delay_seconds=130, timeout_seconds=300),
        JobSpec("tradingos.track", "Trading OS: signal tracking", "Follow open signals on real prices and update their Telegram cards", 60,
                tradingos_track, initial_delay_seconds=60, timeout_seconds=300),
        JobSpec("telegram.ingest", "Telegram ingestion", "Fetch new messages from authorised chats (read-only) and answer bot commands; each run keeps listening for TELEGRAM_LISTEN_SECONDS so replies come within about a second", s.job_telegram_ingest_seconds, telegram_ingest, initial_delay_seconds=5, timeout_seconds=s.telegram_listen_seconds + 60,
                max_backoff_seconds=60,  # a failed listen retries within a minute, never 30 (TG-4)
                own_lane=True),  # its own always-on loop, never behind the one-at-a-time lane (AR-3 / TG-2)
        JobSpec("community.process", "Conversation processing", "Classify messages, detect questions, group into topics", s.job_community_process_seconds, community_process, initial_delay_seconds=20),
        JobSpec("community.topics", "Topic analysis", "Update topic trends, name topics, word recurring questions", s.job_community_topics_seconds, community_topics, initial_delay_seconds=40),
        JobSpec("community.summary.recent", "Recent activity summary", "Summarise the last few hours of each chat", s.job_summary_recent_seconds, summary_recent, initial_delay_seconds=120),
        JobSpec("community.summary.daily", "Daily summary", "Summarise yesterday for each chat", s.job_summary_daily_seconds, summary_daily, initial_delay_seconds=180),
        JobSpec("community.memories", "Memory extraction", "Propose community memories from summaries (for review)", s.job_memory_extraction_seconds, memories, initial_delay_seconds=240),
        JobSpec("content.opportunities", "Content opportunities", "Turn rising topics and recurring questions into content ideas", s.job_opportunities_seconds, opportunities, initial_delay_seconds=300),
        JobSpec("knowledge.reindex", "Knowledge indexing", "Embed knowledge that is not yet searchable by meaning", s.job_knowledge_reindex_seconds, reindex, initial_delay_seconds=10),
    ]

    # --- Phase 3B/4A ----------------------------------------------------------------------------

    async def x_ingest(ctx: JobContext) -> dict[str, Any]:
        if not x_credentials(s).configured:
            raise JobSkipped("X is not configured (add credentials on X › Connection)")
        state = get_connector_state(ctx.db, Platform.X)
        if state.paused:
            raise JobSkipped("X reads are paused")
        if state.blocked_until and state.blocked_until > ctx.now:
            raise JobSkipped(f"X rate limit / usage cap: waiting until {state.blocked_until:%H:%M} UTC")
        if not state.capabilities:
            raise JobSkipped("Run 'Test connection' on X › Connection first")
        try:
            report = await ingest_x(ctx.db, s, runtime.x, runtime.embedder)
        except XAuthError as exc:
            state = get_connector_state(ctx.db, Platform.X)
            state.status, state.last_error, state.last_error_at = "error", str(exc), utcnow()
            runtime.x.status, runtime.x.detail = "error", str(exc)
            ctx.db.commit()
            ActivityLogger(ctx.db).log("x_error", f"X connection problem: {exc}", level=ActivityLevel.ERROR)
            raise
        if report.new_posts:
            then("x.opportunities", 10)
            then("cross.signals", 20)
            ActivityLogger(ctx.db).log("x_ingested", f"Read {report.new_posts} new X post(s) from your monitoring rules, watchlist, mentions and own posts")
        if report.stopped:
            ActivityLogger(ctx.db).log("x_ingest_limited", f"X reading stopped early: {report.stopped}", level=ActivityLevel.WARNING)
        return report.as_dict()

    async def x_own(ctx: JobContext) -> dict[str, Any]:
        """Only Price Chat's own new X posts (one small incremental read): what Read & Earn shows members. Runs where the
        website's database is (production), even when the full X reading runs on another machine."""
        if not x_credentials(s).configured:
            raise JobSkipped("X is not configured (add credentials on X › Connection)")
        state = get_connector_state(ctx.db, Platform.X)
        if state.paused:
            raise JobSkipped("X reads are paused")
        if state.blocked_until and state.blocked_until > ctx.now:
            raise JobSkipped(f"X rate limit / usage cap: waiting until {state.blocked_until:%H:%M} UTC")
        if not state.capabilities:
            raise JobSkipped("Run 'Test connection' on X › Connection first")
        report = await ingest_x(ctx.db, s, runtime.x, runtime.embedder, only_own=True)
        return report.as_dict()

    async def newsdesk_tick(ctx: JobContext) -> dict[str, Any]:
        from app.newsdesk import engine as desk

        return await desk.tick(ctx.db, s, runtime.x, get_agent_config(ctx.db).id, ctx.now)

    async def newsdesk_telegram(ctx: JobContext) -> dict[str, Any]:
        from app.newsdesk import telegram as lane

        if not s.telegram_configured:
            raise JobSkipped("Telegram bot token not set")
        client = make_client(s)
        try:
            out = await lane.tick(ctx.db, s, client, ctx.now)
        finally:
            await client.aclose()
        if out.get("sent") and not out.get("telegram_only"):  # Telegram just posted: X posts the same event now, not on its own tick minutes later
            from app.newsdesk import engine as desk

            try:
                out["x"] = await desk.follow_telegram(ctx.db, s, runtime.x, get_agent_config(ctx.db).id, ctx.now)
            except Exception as e:  # noqa: BLE001 - X's own tick picks it up; Telegram's result stands
                out["x"] = f"X follows on its own tick ({type(e).__name__})"
        return out

    async def approved_retractions(ctx: JobContext) -> dict[str, Any]:
        """Owner-approved deletions (ND_APPROVED_RETRACTIONS): Admin's Corrections path run in production, audited (app/newsdesk/corrections)."""
        from app.newsdesk import corrections

        if not (s.nd_approved_retractions or "").strip():
            raise JobSkipped("no approved retractions")
        return await corrections.run_approved(ctx.db, s.nd_approved_retractions, settings=s, x_runtime=runtime.x)

    async def radar_pass(ctx: JobContext) -> dict[str, Any]:
        """Terminal Intelligence Radar (app/radar, owner 2026-12-01): remember, thread, contradictions, narratives; AI on the PC only, after the
        AI editor. Internal: never publishes, never writes the editor's tables."""
        import asyncio

        from app.radar import engine

        if s.radar_mode == "off":
            raise JobSkipped("RADAR_MODE is off")
        return await asyncio.to_thread(engine.tick, ctx.db, ctx.now, s)  # the daily report has its own job now (newsdesk.daily_report)

    async def daily_report(ctx: JobContext) -> dict[str, Any]:
        """Owner, 2026-12-05 ("restore daily reports"): the owner's two 08:00 UTC Telegram reports in a job of their own. They used to run
        inside the radar and AI-editor passes, so with those jobs disabled neither report was ever sent. Each is sent once a day (its own
        sent-marker). The editor's report is run here only while the editor job itself is off (it shares the editor's state)."""
        from app.terminal import dailyops

        out: dict[str, Any] = {}
        try:  # owner, 2026-12-05: the Terminal's "why nothing is publishing", in the log too, whenever it changes
            from app.terminal import ops

            q = ops.quiet(ctx.db, ctx.now, s)
            nx = q.get("next") or {}
            line = (f"last Telegram post {q['last_post_min']} min ago; lane: {q['why'] or 'no reason recorded'}; next: "
                    + (f"#{nx['id']} score {nx['score']} \"{nx['headline'][:90]}\" blocked by: {nx['blocker'][:160]}" if nx else "no story waiting or rated")
                    + f"; lost 24h: {len(q['lost'])}")
            if not _STATUS_SAID or _STATUS_SAID[0] != line:
                _STATUS_SAID[:] = [line]
                logger.info("terminal status: %s", line)
        except Exception as e:  # noqa: BLE001 - a status line never stops the reports
            ctx.db.rollback()
            logger.warning("terminal status: unavailable (%s)", type(e).__name__)
        try:  # owner, 2026-12-06: Market Battles watched on the server (posted, pinned, settled, re-read, results), alerts once each
            from app.terminal import battlewatch

            out["battles"] = await battlewatch.watch(ctx.db, ctx.now, s)
        except Exception as e:  # noqa: BLE001 - the watch never stops the reports
            ctx.db.rollback()
            out["battles"] = f"failed: {type(e).__name__}"
            logger.warning("battlewatch failed (%s)", type(e).__name__)
        try:
            out["ops"] = await dailyops.tick(ctx.db, ctx.now, s)
        except Exception as e:  # noqa: BLE001 - one report never stops the other
            ctx.db.rollback()
            out["ops"] = f"failed: {type(e).__name__}"
        if "newsdesk.editor" in s.jobs_off(["newsdesk.editor"]):
            try:
                from app.terminal import edreport, editor as ed

                st, state = ed._state(ctx.db, ctx.now)
                out["editor"] = await edreport.tick(ctx.db, ctx.now, s, state)
                ed._save(st, state, ctx.now)
                ctx.db.commit()
            except Exception as e:  # noqa: BLE001
                ctx.db.rollback()
                out["editor"] = f"failed: {type(e).__name__}"
        return out

    async def radar_catalysts(ctx: JobContext) -> dict[str, Any]:
        """The Catalyst Radar's official calendars (app/radar/catalysts.refresh): the Fed's FOMC calendar and the BEA's release dates, free
        public pages, every 6 hours; only with RADAR_MODE=shadow."""
        import httpx

        from app.radar import catalysts

        if s.radar_mode == "off":
            raise JobSkipped("RADAR_MODE is off")
        async with httpx.AsyncClient(follow_redirects=True) as client:
            return await catalysts.refresh(ctx.db, ctx.now, client)

    async def viral_discovery(ctx: JobContext) -> dict[str, Any]:
        """The Viral Radar's discovery reads (app/radar/viral.discover): only with RADAR_MODE=shadow and VIRAL_RADAR_READS=on, inside its own
        daily cap, the account's X budget and the posting reserve."""
        from app.radar import viral
        from app.social.x_service import make_x_client

        if s.radar_mode == "off" or s.viral_radar_reads != "on":
            raise JobSkipped("Viral Radar reads are off")
        return await viral.discover(ctx.db, ctx.now, s, make_x_client(ctx.db, s, runtime.x))

    async def findings_pass(ctx: JobContext) -> dict[str, Any]:
        """Terminal original findings (app/terminal/findings): collect, settle the originality score, the owner's daily digest."""
        import asyncio

        from app.terminal import findings

        if s.terminal_findings != "on":
            raise JobSkipped("TERMINAL_FINDINGS is off")
        out = await asyncio.to_thread(findings.tick, ctx.db, ctx.now)
        out["settled"] = findings.settle_exclusive(ctx.db, ctx.now)
        out["digest"] = await findings.daily_digest(ctx.db, s, ctx.now)
        try:  # 2026-11-30: the daily X follower-acquisition numbers to the owner (stored data only, no X read)
            from app.social import x_conversion

            out["x_growth"] = await x_conversion.send_daily(ctx.db, s, ctx.now)
        except Exception as e:  # noqa: BLE001 - never stops the findings pass
            out["x_growth"] = f"failed: {type(e).__name__}"
        return out

    async def reader_learning(ctx: JobContext) -> dict[str, Any]:
        """Reader learning (app/newsdesk/readers): lessons from the owner's imported Telegram Statistics, re-checked daily. No reads, no AI."""
        if s.editor_reader_learning == "off":
            raise JobSkipped("EDITOR_READER_LEARNING is off")
        from app.newsdesk import readers

        out = readers.learn(ctx.db, ctx.now, s)
        ctx.db.commit()
        return out

    async def x_learning_report(ctx: JobContext) -> dict[str, Any]:
        """X engagement learning: read-only, stored snapshots only (no X reads, no AI calls)."""
        if s.x_learning_report != "on":
            raise JobSkipped("X_LEARNING_REPORT is off")
        from app.social import x_learning

        return x_learning.run(ctx.db)

    async def x_conversion_report(ctx: JobContext) -> dict[str, Any]:
        """The X follower-conversion audit (app/social/x_conversion), logged as JSON lines. Read only."""
        from app.social import x_conversion

        if s.x_conversion_report != "on":
            raise JobSkipped("X_CONVERSION_REPORT is off")
        payload: dict[str, Any] = {"report": x_conversion.report(ctx.db, 30, ctx.now)}
        from app.social import x_engagement

        payload["engagement"] = x_engagement.engagement_summary(ctx.db, ctx.now, 30)  # 2026-11-30: likes without replies, commenters
        try:
            payload["profile"] = await x_conversion.profile(ctx.db, s, runtime.x)
        except Exception as e:  # noqa: BLE001 - the report stands without the profile read
            payload["profile"] = f"not read: {type(e).__name__}: {str(e)[:160]}"
        return {"logged_parts": x_conversion.log_report(payload)}

    async def x_engagement(ctx: JobContext) -> dict[str, Any]:
        """Replies to our X posts (read only) and, during the engagement test, drafted replies for approval (app/social/x_engagement)."""
        from app.social import x_engagement as xe

        if s.x_engagement_read != "on" and s.x_engagement_test != "on":
            raise JobSkipped("X_ENGAGEMENT_READ and X_ENGAGEMENT_TEST are off")
        out: dict[str, Any] = {"read": await xe.read_comments(ctx.db, s, runtime.x)}
        if s.x_engagement_test == "on":
            out["drafts"] = xe.draft_replies(ctx.db, s, ctx.now)
        from app.models.newsdesk import NdSettings
        from app.social import x_conversion

        st = ctx.db.get(NdSettings, 1)
        day = ctx.now.date().isoformat()
        if st is not None and (st.state or {}).get("x_engagement_logged") != day:  # once a day: the audit, readable in the logs
            x_conversion.log_report({"engagement": xe.engagement_summary(ctx.db, ctx.now, 30), "read": out["read"]})
            st.state = {**(st.state or {}), "x_engagement_logged": day}
            ctx.db.commit()
        logger.info("x engagement pass: %s", {k: v for k, v in out.items()})
        return out

    async def market_lane(ctx: JobContext) -> dict[str, Any]:
        from app.newsdesk import marketlane

        if marketlane.mode(s) == "off":
            raise JobSkipped("market alerts are off (TERMINAL_MARKET_ALERTS / TERMINAL_MARKET_FIRST)")
        if not s.telegram_configured:
            raise JobSkipped("Telegram bot token not set")
        client = make_client(s)
        try:
            return await marketlane.tick(ctx.db, s, client, ctx.now)
        finally:
            await client.aclose()

    async def benchmark(ctx: JobContext) -> dict[str, Any]:
        from app.terminal import benchmark as bench

        if s.terminal_benchmark == "off":
            raise JobSkipped("TERMINAL_BENCHMARK is off")
        return await bench.tick(ctx.db, ctx.now)

    async def pulse(ctx: JobContext) -> dict[str, Any]:
        from app.pulse import engine as pulse_engine
        from app.pulse import modes as pulse_modes

        if pulse_modes.mode(s) == "off":
            raise JobSkipped("PULSE_MODE is off")
        return await pulse_engine.tick(ctx.db, s, ctx.now)  # no Telegram client: shadow and approval never send from here

    async def pulse_metrics(ctx: JobContext) -> dict[str, Any]:
        from app.pulse import metrics as pulse_m
        from app.pulse import modes as pulse_modes

        if not pulse_modes.own_metrics(s):
            raise JobSkipped("PULSE_OWN_METRICS is off (until the Telegram terms question is clarified)")
        if not s.telegram_configured:
            raise JobSkipped("Telegram bot token not set")
        client = make_client(s)
        try:
            return await pulse_m.tick(ctx.db, s, client, ctx.now, runtime.telegram_account)
        finally:
            await client.aclose()

    async def editor(ctx: JobContext) -> dict[str, Any]:
        from app.terminal import editor as ed

        if s.terminal_editor == "off":
            raise JobSkipped("TERMINAL_EDITOR is off")
        if not s.intel_enabled:
            raise JobSkipped("INTEL_ENABLED is off: no model can decide")
        from app.terminal import edpublish

        client = None
        if edpublish.switch(s) == "telegram" and s.telegram_configured:  # only ever built when the owner armed the pipeline (still 7-day locked)
            client = make_client(s)
        try:
            return await ed.tick(ctx.db, ctx.now, s, client)
        finally:
            if client is not None:
                await client.aclose()

    async def editor_signals(ctx: JobContext) -> dict[str, Any]:
        from app.terminal import signals

        if s.terminal_editor == "off":
            raise JobSkipped("TERMINAL_EDITOR is off")
        return await signals.tick(ctx.db, ctx.now)

    async def newsdesk_metrics(ctx: JobContext) -> dict[str, Any]:
        from app.newsdesk import engine as desk

        if s.x_perf_history_enabled:  # newsdesk.x_history reads these posts at 1 h / 6 h / 24 h / 72 h / 7 d and keeps nd_posts.metrics current
            raise JobSkipped("Covered by X performance history (newsdesk.x_history); X_PERF_HISTORY_ENABLED=false brings this daily read back")
        return await desk.collect_metrics(ctx.db, s, runtime.x, ctx.now)

    async def trending_tick(ctx: JobContext) -> dict[str, Any]:
        from app.trending import engine as trending

        return await trending.tick(ctx.db, s, runtime.x, get_agent_config(ctx.db).id, ctx.now)

    async def trending_metrics(ctx: JobContext) -> dict[str, Any]:
        from app.trending import engine as trending

        if s.x_perf_history_enabled:  # newsdesk.x_history keeps tt_posts.metrics current
            raise JobSkipped("Covered by X performance history (newsdesk.x_history); X_PERF_HISTORY_ENABLED=false brings this daily read back")
        return await trending.collect_metrics(ctx.db, s, runtime.x, ctx.now)

    async def x_history(ctx: JobContext) -> dict[str, Any]:
        from app.social import x_history as xh

        out = await xh.collect(ctx.db, s, runtime.x, ctx.now)
        if out.get("skipped"):
            raise JobSkipped(out["skipped"])
        return out

    async def x_followers(ctx: JobContext) -> dict[str, Any]:
        from app.social import x_history as xh

        out = await xh.snapshot_followers(ctx.db, s, runtime.x, ctx.now)
        if out.get("skipped"):
            raise JobSkipped(out["skipped"])
        return out

    async def x_opps(ctx: JobContext) -> dict[str, Any]:
        agent_id = get_agent_config(ctx.db).id
        report = await detect_x_opportunities(
            ctx.db, runtime.router(ctx.db), agent_id, build_retriever(ctx.db, runtime, agent_id), s,
            runtime.embedder.model if runtime.embedder else None,
        )
        if report.created:
            ActivityLogger(ctx.db, agent_id).log(
                "x_opportunities_detected", f"Found {report.created} X opportunit{'y' if report.created == 1 else 'ies'} (suggestions only; nothing is posted)",
                details={"ids": report.ids},
            )
        return {"screened": report.screened, "relevant": report.relevant, "created": report.created, "set_aside": report.set_aside,
                "model_calls": report.model_calls, "salvaged": report.salvaged, "unscreened": report.unscreened,
                "advice_failed": report.advice_failed}

    async def cross(ctx: JobContext) -> dict[str, Any]:
        report = await detect_cross_signals(ctx.db, runtime.router(ctx.db), runtime.embedder.model if runtime.embedder else None)
        if report.new:
            ActivityLogger(ctx.db).log("cross_signal_detected", f"{report.new} topic(s) are now active in both Telegram and X (informational signal)")
            then("opportunities.rank", 10)
        return {"topics_checked": report.topics_checked, "active": report.active, "new": report.new, "stale": report.stale}

    async def merges(ctx: JobContext) -> dict[str, Any]:
        report = await suggest_merges(ctx.db, runtime.router(ctx.db))
        if report.suggested:
            ActivityLogger(ctx.db).log("topic_merge_suggested", f"{report.suggested} possible topic merge(s) to review on Community › Topics")
        return {"candidates": report.candidates, "suggested": report.suggested}

    async def rank(ctx: JobContext) -> dict[str, Any]:
        return {"ranked": await rank_opportunities(ctx.db, get_agent_config(ctx.db).id, runtime.embedder, ctx.now)}

    async def expire(ctx: JobContext) -> dict[str, Any]:
        return {"expired": expire_pending(ctx.db)}

    async def youtube_sync(ctx: JobContext) -> dict[str, Any]:
        from app.youtube import service as yt

        if yt.mode(ctx.db, s) is None:
            raise JobSkipped("YouTube is not connected (YouTube page)")
        if not get_connector_state(ctx.db, Platform.YOUTUBE).account_external_id:
            raise JobSkipped("Choose the Price Chat YouTube channel first")
        paused = yt.quota_paused_until(ctx.db, ctx.now)
        if paused is not None:  # YouTube refuses every call until its quota resets: wait instead of failing every run
            raise JobSkipped(f"YouTube's daily API quota is used up; syncing resumes after {paused:%H:%M} UTC")
        return (await yt.sync(ctx.db, s, runtime.youtube)).as_dict()

    async def growth_snapshots(ctx: JobContext) -> dict[str, Any]:
        from app.analytics.snapshots import snapshot_telegram

        return await snapshot_telegram(ctx.db, s, runtime)

    async def combot_sync(ctx: JobContext) -> dict[str, Any]:
        from app.members import combot, reputation

        rs = reputation.settings(ctx.db)
        if rs.combot_mode != "api":
            raise JobSkipped("Combot API is not connected (Members › Reputation sources)")
        return await combot.sync(ctx.db, s, runtime.members_transport)

    async def members_verify(ctx: JobContext) -> dict[str, Any]:
        from app.api.routes.website import _links, _settings
        from app.members import missions, verified

        from app.members import referrals, telegram_missions
        from app.telegram.service import make_client

        crew_out: dict[str, Any] = {}
        if s.telegram_configured:  # what the bot can see of the announcement channel decides which missions are offered
            from app.members import crew

            tg = make_client(s, runtime.telegram.transport)
            try:
                await telegram_missions.check_channel(ctx.db, tg)
            except Exception as exc:  # Telegram unavailable: keep the last known state
                ctx.db.rollback()
                logger.warning("Announcement channel check failed: %s", exc)
            try:  # Invite your crew: friends who joined the community through a member's invite (paid after the check period)
                crew_out = await crew.verify(ctx.db, tg)
            except Exception as exc:  # noqa: BLE001
                ctx.db.rollback()
                logger.warning("Crew invite check failed: %s", exc)
            finally:
                await tg.aclose()
        gen = missions.generate(ctx.db, _links(ctx.db, _settings(ctx.db)).get("telegram"))
        out = {"missions": gen, "telegram": verified.telegram_participation(ctx.db), "telegram_messages": verified.telegram_message_xp(ctx.db),
               "x": verified.x_interactions(ctx.db),
               "referrals": referrals.sweep(ctx.db), "crew": crew_out}
        if x_credentials(s).configured:
            from app.social.x_service import make_x_client

            client = make_x_client(ctx.db, s, runtime.x)
            try:
                out["reposts"] = await missions.verify_reposts(ctx.db, client)
            except Exception as exc:  # budget reached, X unavailable...: reported, never fatal for the other checks
                out["reposts"] = {"error": str(exc)[:200]}
            finally:
                await client.aclose()
        return out

    specs += [
        JobSpec("combot.sync", "Combot reputation sync", "Refresh historical Telegram reputation from Combot's official API (if connected)",
                s.job_combot_sync_seconds, combot_sync, initial_delay_seconds=300, timeout_seconds=600),
        JobSpec("members.verify", "Price Chat XP: missions & verified activity",
                "Create missions from new Price Chat content; award XP for linked members' verified activity (authorised Telegram chats, ingested X posts)",
                s.job_members_verify_seconds, members_verify, initial_delay_seconds=120, timeout_seconds=300),
        JobSpec("x.ingest", "X reading", "Read own posts, mentions, monitoring rules and watched accounts (read-only, budgeted)", s.job_x_ingest_seconds, x_ingest, initial_delay_seconds=60, timeout_seconds=300),
        JobSpec("newsdesk.tick", "News Desk", "Read news and prices, verify and queue posts for X, publish what's due (dry run until switched live in X › News Desk)",
                s.job_newsdesk_seconds, newsdesk_tick, initial_delay_seconds=120, timeout_seconds=240),
        JobSpec("newsdesk.telegram", "News Desk: Telegram", "Post verified crypto stories to the announcement channel through the Price Chat bot, within its limits (Admin › X › News Desk)",
                s.job_newsdesk_telegram_seconds, newsdesk_telegram, initial_delay_seconds=60, timeout_seconds=150),
        # the Terminal's market lane (app/newsdesk/marketlane): under newsdesk. so production's SCHEDULER_ONLY_JOBS runs it with no env change
        JobSpec("newsdesk.retractions", "News Desk: approved retractions", "Owner-approved deletions of published posts, through Corrections (audited)",
                120, approved_retractions, initial_delay_seconds=45, timeout_seconds=120),
        JobSpec("newsdesk.findings", "Terminal: original findings", "Unexplained moves, records, anomalies, divergences, flow, narratives and Growth originals into one approval queue; Community Radar (internal)",
                300, findings_pass, initial_delay_seconds=120, timeout_seconds=240),
        # the Intelligence Radar (app/radar): under newsdesk. so production's SCHEDULER_ONLY_JOBS runs it with no env change; RADAR_MODE gates it
        JobSpec("newsdesk.radar", "Terminal: Intelligence Radar", "Remembers what Terminal sees (180 days, compact metadata), threads developing stories, finds narratives and contradictions, compares with the benchmark desks; AI on the owner's PC only, after the AI editor. Never publishes",
                300, radar_pass, initial_delay_seconds=150, timeout_seconds=240),
        JobSpec("newsdesk.radar_catalysts", "Terminal: Catalyst Radar calendars", "The Federal Reserve's FOMC calendar and the BEA's release dates (free official pages), every 6 hours; only with RADAR_MODE=shadow",
                21600, radar_catalysts, initial_delay_seconds=240, timeout_seconds=90),
        JobSpec("newsdesk.viral_discovery", "Terminal: Viral Radar discovery", "Targeted X searches only on the radar's most valuable live subjects (max 3 a day, top 3 authors, a same-day re-read of the leader): off until the owner turns on VIRAL_RADAR_READS; own caps ($0.50/day, $8/month), $10 of the month kept for the X experiment and posting, the posting reserve",
                3600, viral_discovery, initial_delay_seconds=300, timeout_seconds=120),
        JobSpec("newsdesk.reader_learning", "Readers: what they enjoy", "Lessons from the Telegram Statistics numbers you import (Terminal › AI Editor › "
                "Readers): posts compared at equal age within their week, each lesson kept only while it would have ranked newer posts better; "
                "shadow reports only, live adds a small ranking preference (EDITOR_READER_LEARNING). Nothing read, nothing spent",
                86400, reader_learning, initial_delay_seconds=300, timeout_seconds=120),
        JobSpec("newsdesk.x_learning", "X: engagement learning", "What gets engagement on Price Chat's X posts (topic, headline, names, "
                "discussion, records, picture, time) at equal ages, distribution vs content, and the AI editor's shadow pattern weights. "
                "Stored snapshots only, nothing spent, publishing unchanged", 86400, x_learning_report, initial_delay_seconds=240, timeout_seconds=300),
        JobSpec("newsdesk.x_conversion_report", "X: follower-conversion audit", "Impressions, profile visits and follows by content type, logged (read only)",
                21600, x_conversion_report, initial_delay_seconds=150, timeout_seconds=180),
        JobSpec("newsdesk.x_engagement", "X: replies and engagement", "Replies to Price Chat's X posts (read only); drafted answers for approval during the engagement test",
                1800, x_engagement, initial_delay_seconds=200, timeout_seconds=180),
        JobSpec("newsdesk.market_lane", "Terminal: market lane", "Verified market moves to Telegram as they happen (Hyperliquid prices; off until TERMINAL_MARKET_FIRST is preview or live)",
                s.job_market_lane_seconds, market_lane, initial_delay_seconds=90, timeout_seconds=150),
        # the Terminal benchmark (app/terminal/benchmark): under newsdesk. so production's SCHEDULER_ONLY_JOBS runs it with no env change
        JobSpec("newsdesk.benchmark", "Terminal: benchmark", "Other news desks' public Telegram posts compared with ours: missed stories, delays, stories we broke first (reads t.me public previews only; off until TERMINAL_BENCHMARK=on)",
                s.job_benchmark_seconds, benchmark, initial_delay_seconds=150, timeout_seconds=120),
        # Telegram Pulse (app/pulse): under newsdesk. so production's SCHEDULER_ONLY_JOBS runs them with no env change; PULSE_MODE and
        # PULSE_OWN_METRICS gate them (both off by default)
        JobSpec("newsdesk.pulse", "Telegram Pulse", "Trending Topics, Radar early themes, News Desk events the Terminal skipped and your /pulse submissions as one ranking: scope, verification (2 independent outlets or a primary source), our own draft through every gate and an adaptive limit. Shadow records what WOULD be published; approval waits for you. Never publishes on its own (off until PULSE_MODE)",
                s.job_pulse_seconds, pulse, initial_delay_seconds=260, timeout_seconds=180),
        JobSpec("newsdesk.pulse_metrics", "Telegram Pulse: own channel", "Our channel's subscriber count (hourly), reaction totals, views when PULSE_OWN_VIEWS, snapshots at 1/6/24/72 h (off until PULSE_OWN_METRICS)",
                s.job_pulse_metrics_seconds, pulse_metrics, initial_delay_seconds=280, timeout_seconds=120),
        JobSpec("newsdesk.daily_report", "Terminal: daily reports", "The owner's one daily executive report at 06:00 UTC (10:00 Dubai: growth, news, ads, community, approvals, critical problems, priorities); the detailed reports are on the dashboard (OWNER_REPORT=legacy: the two 08:00 UTC reports as before); never publishes",
                600, daily_report, initial_delay_seconds=320, timeout_seconds=120),
        JobSpec("newsdesk.editor", "Terminal: AI editor (shadow)", "The model decides which stories are worth publishing; deterministic checks verify; records what it would publish and when (never posts; off until TERMINAL_EDITOR=shadow)",
                s.job_editor_seconds, editor, initial_delay_seconds=200, timeout_seconds=50),
        JobSpec("newsdesk.editor_signals", "Terminal: AI editor primary signals", "SEC 8-K filings, exchange announcements and listings (OKX, Bybit, Upbit, Binance, Coinbase, Hyperliquid) and market moves, anomalies, records and cross-asset patterns from the market lane's readings, fed to the AI editor (never posts; off until TERMINAL_EDITOR=shadow)",
                s.job_signals_seconds, editor_signals, initial_delay_seconds=230, timeout_seconds=90),
        JobSpec("newsdesk.metrics", "News Desk: post metrics", "Read impressions, likes and reposts of the last 3 days' posts (X charges per post read)",
                86400, newsdesk_metrics, initial_delay_seconds=1800, timeout_seconds=120),
        # Trending Topics: under the newsdesk. prefix so production's SCHEDULER_ONLY_JOBS (which lists newsdesk.) runs it with no env change
        JobSpec("newsdesk.trending", "Trending Topics", "Read Google Trends, Reddit, X and the News Desk's stories, score trending topics and suggest tweets (Approval mode and dry run unless switched in X › Trending Topics)",
                s.job_trending_seconds, trending_tick, initial_delay_seconds=240, timeout_seconds=180),
        JobSpec("newsdesk.trending_metrics", "Trending Topics: post metrics", "Read impressions, likes, reposts and replies of the last 3 days' trend posts (owned reads)",
                86400, trending_metrics, initial_delay_seconds=2400, timeout_seconds=120),
        # X performance history (app/social/x_history): under newsdesk. so production's SCHEDULER_ONLY_JOBS runs them with no env change
        JobSpec("newsdesk.x_history", "X performance history", "Metrics curve of every Price Chat X post at ~1 h, 6 h, 24 h, 72 h and 7 d (owned reads, 100 posts a request; never spends the posting reserve)",
                s.job_x_history_seconds, x_history, initial_delay_seconds=420, timeout_seconds=180),
        JobSpec("newsdesk.x_followers", "X followers (hourly)", "Price Chat's X followers, following and post count once an hour for the growth dashboard (one account read)",
                s.job_x_followers_seconds, x_followers, initial_delay_seconds=480, timeout_seconds=60),
        JobSpec("x.own", "X: Price Chat's own posts", "Read Price Chat's own new X posts for Read & Earn (one incremental request, budgeted)",
                s.job_x_own_seconds, x_own, initial_delay_seconds=90, timeout_seconds=120),
        JobSpec("x.opportunities", "X opportunities", "Find X posts where Price Chat could add value (suggestions only)", s.job_x_opportunities_seconds, x_opps, initial_delay_seconds=360),
        JobSpec("cross.signals", "Cross-platform signals", "Spot topics active on both Telegram and X", s.job_cross_signals_seconds, cross, initial_delay_seconds=400),
        JobSpec("topic.merges", "Topic merge suggestions", "Suggest topics that may be the same (you decide)", s.job_topic_merge_seconds, merges, initial_delay_seconds=500),
        JobSpec("opportunities.rank", "Opportunity ranking", "Re-rank content opportunities with transparent signals and your feedback", s.job_opportunity_rank_seconds, rank, initial_delay_seconds=90),
        JobSpec("approvals.expire", "Approval expiry", "Expire proposed actions nobody decided on within 48 hours", s.job_approvals_expire_seconds, expire, initial_delay_seconds=30),
        JobSpec("youtube.sync", "YouTube sync", "Find new uploads on the Price Chat YouTube channel and update the website (read-only)",
                s.job_youtube_sync_seconds, youtube_sync, initial_delay_seconds=45, timeout_seconds=180),
        JobSpec("growth.snapshots", "Growth snapshots", "Record Telegram member and message counts for the growth dashboard (free API)",
                TELEGRAM_SNAPSHOT_SECONDS, growth_snapshots, initial_delay_seconds=150, timeout_seconds=120),
    ]

    async def brand_tick(ctx: JobContext) -> dict[str, Any]:
        """Brand Manager: plans, publishes and measures for every brand with AUTO on (light: no AI, no rendering here)."""
        from app.brand_manager import engine as bm_engine

        return await bm_engine.tick(ctx.db, s, transport=getattr(runtime, "bm_transport", None), now=ctx.now)

    async def brand_trends(ctx: JobContext) -> dict[str, Any]:
        """Brand Manager trend scan: counts the words finance and crypto headlines use today vs the past week (no AI)."""
        from app.brand_manager import trends as bm_trends

        return await bm_trends.refresh(ctx.db, ctx.now, transport=getattr(runtime, "bm_transport", None))

    async def lunch_bot(ctx: JobContext) -> dict[str, Any]:
        """Earn › Arbitrage › Lunch Bot: paper trades pump.fun launches at real on-chain prices (no keys, no transactions)."""
        from app.arbitrage import lunch, lunch_stream

        if not s.lunch_bot_enabled:
            lunch_stream.stop()  # its live feed and fast check stop with it
            raise JobSkipped("Lunch Bot is off (LUNCH_BOT_ENABLED)")
        try:
            return await lunch.tick(ctx.db, ctx.now, s.solana_rpc_url, transport=getattr(runtime, "lunch_transport", None), stream=True,
                                    stream_key=s.pumpportal_api_key.get_secret_value() if s.pumpportal_api_key else None)
        except Exception as exc:
            lunch.record_error(exc)
            raise

    async def autodelete(ctx: JobContext) -> dict[str, Any]:
        """Main chat: delete the bot's own messages a few minutes after they were sent (never Bot Chat)."""
        from app.telegram.service import make_client
        from app.tradingos import autodelete as ad

        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        tg = make_client(s, runtime.telegram.transport)
        try:
            return await ad.run(ctx.db, tg, ctx.now)
        finally:
            await tg.aclose()

    async def vortex_expire(ctx: JobContext) -> dict[str, Any]:
        """Vortex trade checks: placeholders still unanswered after 60 s become the bot's own assessment."""
        from app.telegram.service import make_client
        from app.tradingos import assist

        if not assist.stale(ctx.db, ctx.now):
            return {"expired": 0}
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        tg = make_client(s, runtime.telegram.transport)
        try:
            return {"expired": await assist.expire(ctx.db, tg, ctx.now)}
        finally:
            await tg.aclose()

    async def committee_outcomes(ctx: JobContext) -> dict[str, Any]:
        """Kiwi AI Investment Committee: score finished runs at 1h / 4h / 24h / 7d from Hyperliquid candles (read-only)."""
        from app.committee import outcomes

        return await outcomes.resolve(ctx.db, ctx.now)

    async def committee_paper(ctx: JobContext) -> dict[str, Any]:
        """Kiwi AI Investment Committee: book finished LONG / SHORT runs in the PAPER book and replay them on real candles."""
        from app.committee import paper

        return await paper.run_job(ctx.db, ctx.now)

    async def committee_llm_expire(ctx: JobContext) -> dict[str, Any]:
        """Kiwi AI Investment Committee: LLM calls Vortex didn't answer within 90 s are expired (their roles use rules); runs
        stuck in queued / running (10 min, or left by a previous process: so also right after a start) are failed as
        "interrupted by a restart" and their Telegram placeholder says so."""
        from app.committee import orchestrator, remote
        from app.tradingos import committeecmd

        out: dict[str, Any] = {"expired": remote.expire(ctx.db, ctx.now)}
        if orchestrator.stuck(ctx.db, ctx.now):
            client = None
            if s.telegram_configured:
                from app.telegram.service import make_client

                client = make_client(s, runtime.telegram.transport)
            try:
                out["interrupted"] = await committeecmd.recover(ctx.db, client, ctx.now)
            finally:
                if client is not None:
                    await client.aclose()
        return out

    async def funding_alerts(ctx: JobContext) -> dict[str, Any]:
        """Earn › Funding Arb: post wide cross-venue funding spreads (net of estimated fees) to the publish chat. Read-only."""
        from app.arbitrage import funding_alerts as fa
        from app.telegram.service import make_client

        reason = fa.inactive_reason(ctx.db)
        if reason:
            raise JobSkipped(reason)
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        tg = make_client(s, runtime.telegram.transport)
        try:
            return await fa.run(ctx.db, ctx.now, tg)
        finally:
            await tg.aclose()

    async def invites_poll(ctx: JobContext) -> dict[str, Any]:
        """Invite Bot: read new messages in approved groups and private chats (activity, opt-ins, opt-outs). Sends nothing."""
        from app.invites import service as invites_service

        out = await invites_service.poll(ctx.db, s)
        return {**out, "auto_started": invites_service.maybe_auto_send(ctx.db, s)}  # Auto mode: send to whoever just asked

    def _backup_target(ctx: JobContext) -> None:
        url = ctx.db.get_bind().url
        if url.get_backend_name() != "sqlite" or not url.database:
            raise JobSkipped("Only a SQLite database file is backed up this way")
        if not s.portfolio_bucket:
            raise JobSkipped("No storage bucket configured (PORTFOLIO_BUCKET): the backup has nowhere off the volume to go")

    async def system_backup(ctx: JobContext) -> dict[str, Any]:
        import asyncio

        from app.services import db_backup

        _backup_target(ctx)
        return await asyncio.to_thread(db_backup.run, s, ctx.db.get_bind().url.database)

    async def system_backup_check(ctx: JobContext) -> dict[str, Any]:
        """Hourly: is the newest backup in the bucket younger than 26 h? Alerts the owner once when not (or when the bucket
        can't be read), "recovered" when it is again (app/alerts.py). Lists the bucket only; never touches the database file."""
        import asyncio

        from app import alerts
        from app.services import db_backup

        _backup_target(ctx)
        info, error = None, None
        try:
            info = await asyncio.to_thread(db_backup.newest, s, ctx.now)
        except Exception as e:  # noqa: BLE001 - a wrong secret / unreachable bucket is exactly what this job must report
            from app.security.redact import redact_secrets

            error = redact_secrets(f"{type(e).__name__}: {str(e)[:200]}")
        out = await alerts.check_backup_freshness(ctx.db, info, error, settings=s, transport=runtime.telegram.transport, now=ctx.now)
        return {**(info or {"error": error}), **out}

    async def system_restore_test(ctx: JobContext) -> dict[str, Any]:
        """Weekly: restores the newest backup into a temporary directory and checks it (integrity, alembic version, key row
        counts). Never opens the live database. A failure fails the run, and the owner hears at the first one."""
        import asyncio

        from app.services import db_backup

        _backup_target(ctx)
        try:
            from app.db.migrate import _script_heads

            heads = _script_heads()
            head = heads[0] if len(heads) == 1 else None
        except Exception:  # noqa: BLE001 - only used to say whether the copy is on the code's newest migration
            head = None
        return await asyncio.to_thread(db_backup.restore_test, s, ctx.now, None, head)

    async def system_alerts(ctx: JobContext) -> dict[str, Any]:
        """Owner alerts that aren't a failed job: a Brand Manager TikTok sign-in lost / publishing stalled while AUTO is on (app/alerts.py)."""
        from app import alerts

        await alerts.discover_owner_chat(ctx.db, settings=s, transport=runtime.telegram.transport, now=ctx.now)  # no chat set: find it (30 min)
        out = await alerts.check_brand_accounts(ctx.db, settings=s, transport=runtime.telegram.transport, now=ctx.now)
        out["invite_manager"] = await alerts.check_invite_manager(ctx.db, settings=s, transport=runtime.telegram.transport, now=ctx.now)
        # the daily health digest (2026-11-29): the repetitive alerts of the last day in one message, from 05:00 UTC; with OWNER_REPORT=executive
        # (2026-12-27) nothing is sent: the items stay on the dashboard (GET /system/alerts/feed)
        out["digest"] = await alerts.send_digest(ctx.db, settings=s, transport=runtime.telegram.transport, now=ctx.now)
        return out

    async def system_retention(ctx: JobContext) -> dict[str, Any]:
        """Delete rows past their retention window from tables that only grow (app/retention.py)."""
        import asyncio

        from app import retention

        return await asyncio.to_thread(retention.run, ctx.db, ctx.now)

    async def vpn_sync(ctx: JobContext) -> dict[str, Any]:
        """Kiwi VPN: each enabled server's agent status, usage, missing / unknown peers, revoked members (app/vpn/service.py)."""
        import asyncio

        from app.models.vpn import VpnServer
        from app.vpn import service as vpn

        from app import alerts

        if not ctx.db.scalar(select(func.count()).select_from(VpnServer).where(VpnServer.enabled.is_(True))):
            raise JobSkipped("No Vortex VPN servers yet (Admin › Vortex VPN)")
        out = await asyncio.to_thread(vpn.sync_all, ctx.db, ctx.now)
        # the owner hears once when a server goes offline / comes back / passes 90% of its capacity
        return {**out, **await alerts.check_vpn_servers(ctx.db, settings=s, transport=runtime.telegram.transport, now=ctx.now)}

    async def vpn_community(ctx: JobContext) -> dict[str, Any]:
        """Kiwi VPN free for the community (app/vpn/community.py): refreshes the cached "is this Passport's Telegram in the group"
        answer for members with devices, so the 5-minute sync never asks Telegram itself."""
        from app.vpn import community
        from app.vpn import service as vpn

        if not vpn.community_only():
            raise JobSkipped("VPN_FREE_SCOPE is everyone: no membership to check")
        if not vpn.settings(ctx.db).enabled:
            raise JobSkipped("Vortex VPN is closed (Admin › Vortex VPN)")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        pairs = community.due(ctx.db, ctx.now)
        if not pairs:
            return {"checked": 0, "in": 0, "out": 0, "errors": 0}
        client = make_client(s, runtime.telegram.transport)
        try:
            return await community.check(ctx.db, client, pairs, ctx.now)
        finally:
            await client.aclose()

    async def vpn_promo(ctx: JobContext) -> dict[str, Any]:
        """Kiwi VPN's daily promo (app/vpn/promo.py): at most once per UTC day, live in the community group, preview to the owner."""
        from app.vpn import promo

        if promo.mode() == "off":
            raise JobSkipped("KIWI_SERVICES_MODE and VPN_TELEGRAM_MODE are off")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return {"promo": await promo.run(ctx.db, client, ctx.now)}
        finally:
            await client.aclose()

    async def partners_sync(ctx: JobContext) -> dict[str, Any]:
        """Affiliate partners (app/partners/sync.py): read conversions from each connected partner, then thank new ones."""
        from app.partners import registry, sync

        if not any(sync.connected(ctx.db, p) for p in registry.partners(ctx.db) if p.provider == "tune" and p.enabled):
            raise JobSkipped("No partner API connected (Admin › System › API keys)")
        client = make_client(s, runtime.telegram.transport) if s.telegram_configured and registry.telegram_mode() != "off" else None
        try:
            return await sync.run(ctx.db, client, ctx.now)
        finally:
            if client is not None:
                await client.aclose()

    async def partners_promo(ctx: JobContext) -> dict[str, Any]:
        """Affiliate partners (app/partners/promo.py): the support message every 12 hours in the community group, pinned silently."""
        from app.partners import promo, registry

        if registry.telegram_mode() == "off":
            raise JobSkipped("PARTNERS_TELEGRAM_MODE is off")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return {"promo": await promo.run(ctx.db, client, ctx.now)}
        finally:
            await client.aclose()

    async def kiwi_notify(ctx: JobContext) -> dict[str, Any]:
        """Kiwi Services Notify me (app/kiwi/notify.py): one message per subscriber when a service opens; preview: the owner only."""
        from app.kiwi import notify, registry

        if registry.mode() == "off":
            raise JobSkipped("KIWI_SERVICES_MODE is off")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return {"notify": await notify.run(ctx.db, client, ctx.now)}
        finally:
            await client.aclose()

    async def kiwi_launch(ctx: JobContext) -> dict[str, Any]:
        """Kiwi Services (app/kiwi/launch.py): open each approved AI service once a real request was answered end to end."""
        from app.kiwi import launch, registry

        if registry.mode() == "off" or not launch.wanted():
            raise JobSkipped("nothing to launch (KIWI_LAUNCH)")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return {"launch": await launch.run(ctx.db, client, ctx.now)}
        finally:
            await client.aclose()

    async def kiwi_jobs(ctx: JobContext) -> dict[str, Any]:
        """Kiwi customer jobs (app/kiwi/flows.py sweep): lost leases requeued once then failed, unclaimed jobs expired, finished
        ones (re)delivered, text and files wiped within 10 minutes of finishing, idle AI chats forgotten."""
        from sqlalchemy import select

        from app.kiwi import flows
        from app.models.kiwi import KiwiJob

        if ctx.db.scalar(select(KiwiJob.id).where(KiwiJob.wiped_at.is_(None)).limit(1)) is None:
            flows.sweep_sessions()
            raise JobSkipped("no open Vortex AI job")
        if not s.telegram_configured:
            raise JobSkipped("Telegram is not configured")
        client = make_client(s, runtime.telegram.transport)
        try:
            return await flows.sweep(ctx.db, client, ctx.now)
        finally:
            await client.aclose()

    async def vpn_reconcile(ctx: JobContext) -> dict[str, Any]:
        """Kiwi VPN: a lost webhook mustn't lose a payment (app/vpn/billing.py). Does nothing until there are keys and an unfinished payment."""
        import asyncio

        from app.vpn import service as vpn

        return await asyncio.to_thread(vpn.reconcile_payments, ctx.db, ctx.now)

    async def vpn_reminders(ctx: JobContext) -> dict[str, Any]:
        """Kiwi VPN: expiry reminders, in notifications and by email where there's an address. An email that fails isn't retried: the notification and the page still say it."""
        import asyncio
        import html

        import httpx

        from app.services import mailer
        from app.vpn import service as vpn

        emails = await asyncio.to_thread(vpn.due_reminders, ctx.db, ctx.now)
        sent = 0
        for mail in emails:
            try:
                await mailer.send(s, mail["to"], mail["subject"], mail["text"], f"<p>{html.escape(mail['text'])}</p>")
                sent += 1
            except (mailer.MailError, httpx.HTTPError) as e:
                logging.getLogger(__name__).info("vpn: an expiry reminder email wasn't sent: %s", type(e).__name__)
        return {"reminders": len(emails), "emailed": sent}

    specs += [
        JobSpec("vpn.reconcile", "Vortex VPN: unfinished payments", "Every 5 min: asks NOWPayments about payments still waiting, so a lost webhook can't cost a customer their time. Often at first, then rarely, and it gives up after 14 days. Applying an answer twice adds nothing",
                300, vpn_reconcile, initial_delay_seconds=160, timeout_seconds=240),
        JobSpec("vpn.reminders", "Vortex VPN: expiry reminders", "Hourly: tells members with paid time or a free trial when 3 days and 1 day are left, and when it has ended, each once. In notifications, and by email where there's an address",
                3600, vpn_reminders, initial_delay_seconds=400, timeout_seconds=240),
        JobSpec("vpn.sync", "Vortex VPN: server sync", "Every 5 min: reads each VPN server's agent (online, handshakes, this month's bytes), re-adds members' missing peers, removes peers nobody owns and revokes devices of members who no longer qualify (rank dropped, banned). No traffic logs",
                300, vpn_sync, initial_delay_seconds=100, timeout_seconds=240),
        JobSpec("vpn.promo", "Vortex VPN: daily promo", "Every 10 min, posts at most once per UTC day from VPN_PROMO_UTC_HOUR (default 14:00): one branded card with real numbers (registered members, members who used Vortex VPN today) and a Get VPN button. VPN_TELEGRAM_MODE live: the community group; preview: the owner's private chat; off: nothing",
                600, vpn_promo, initial_delay_seconds=420, timeout_seconds=120),
        JobSpec("partners.sync", "Partners: affiliate conversions", "Hourly: reads conversions, commissions and their status (pending, approved, rejected, reversed) from each connected partner API (Surfshark via TUNE), then thanks a confirmed sign-up in the community group (anonymous unless the member opted in; never twice). Skipped while no partner API key is saved",
                3600, partners_sync, initial_delay_seconds=500, timeout_seconds=180),
        JobSpec("partners.promo", "Partners: support message", "Every 10 min: posts a rotating message supporting Price Chat through Surfshark VPN, Anti-Scam and Hyperliquid in the community group every 12 hours (Admin › Partners), never near the 07:00 / 19:00 UTC news peaks, pinned silently in place of the previous promo pin. PARTNERS_TELEGRAM_MODE live: the group; preview: the owner's chat; off: nothing. Never the news channel",
                600, partners_promo, initial_delay_seconds=520, timeout_seconds=120),
        JobSpec("kiwi.notify", "Vortex AI Services: Notify me", "Every 2 min: when a Vortex AI service opens, exactly one message to each member who tapped Notify me (25 a run). KIWI_SERVICES_MODE preview: the owner only; off: nothing",
                120, kiwi_notify, initial_delay_seconds=450, timeout_seconds=90),
        JobSpec("kiwi.launch", "Vortex AI Services: open verified services", "Every minute: each AI service in KIWI_LAUNCH (approved by the owner) is tested with one real request to the owner's private chat, and opened to everyone when the answer arrives. Three failed tests and it stays Upcoming for someone to look at",
                60, kiwi_launch, initial_delay_seconds=90, timeout_seconds=60),
        JobSpec("kiwi.jobs", "Vortex AI Services: customer jobs", "Every 30 s: Vortex AI jobs on the Spark's customer worker. A lost lease goes back to the queue once, then fails; a job nobody takes in 5 min expires (the person is told; nothing is used); finished results that didn't reach Telegram are retried; every job's text and file is wiped within 10 min of finishing (numbers stay); idle AI chats are forgotten after 30 min",
                30, kiwi_jobs, initial_delay_seconds=40, timeout_seconds=60),
        JobSpec("vpn.community", "Vortex VPN: community check", "Every 10 min, while free access is for community members (VPN_FREE_SCOPE=community): asks Telegram whether each member with Vortex VPN devices is still in the community group, once every 6 hours each (getChatMember on their own linked Telegram id only; no member list is read or kept). The sync uses the stored answer. Telegram down: the last answer stays",
                600, vpn_community, initial_delay_seconds=80, timeout_seconds=240),
        JobSpec("system.alerts", "Owner alerts", "Every 10 min: tells the owner on Telegram (Settings › Background jobs › Owner alerts) when a Brand Manager TikTok account is expired or disconnected while AUTO is on, or Brand Manager stops publishing by itself (AUTO blocked or failing, videos past their posting time, failed sends); failing jobs are reported as they happen",
                600, system_alerts, initial_delay_seconds=240, timeout_seconds=60),
        JobSpec("system.backup", "Nightly database backup", "Daily: a consistent copy of the whole database, integrity-checked, gzip-compressed into the private storage bucket (separate from the server's volume); the newest 14 are kept",
                86400, system_backup, initial_delay_seconds=900, timeout_seconds=1800, retry_failed_seconds=3600),
        JobSpec("system.backup_check", "Backup freshness check", "Hourly: checks the newest database backup in the bucket is younger than 26 h and tells the owner on Telegram when it isn't, or when the bucket can't be read (and again when it's fixed). Lists the bucket only",
                3600, system_backup_check, initial_delay_seconds=1200, timeout_seconds=120),
        JobSpec("system.restore_test", "Weekly backup restore test", "Weekly: downloads the newest database backup into a temporary folder, gunzips it, runs SQLite's full integrity check, reads its migration version and counts members and Vortex VPN rows; the owner hears on Telegram if it fails. Never opens the live database",
                7 * 86400, system_restore_test, initial_delay_seconds=5400, timeout_seconds=1800, retry_failed_seconds=86400),
        JobSpec("system.retention", "Data retention", "Daily: deletes old rows from tables that only grow (Brand Manager log and metrics, referral clicks, skipped /signal ideas, finished price alerts, activity log, expired member sessions, read notifications, usage tallies), at most 5,000 per table a run; anything still in use or counted in all-time stats, and the retired Pokémon features' history, is kept (app/retention.py)",
                86400, system_retention, initial_delay_seconds=1500, timeout_seconds=600),
        JobSpec("brand.tick", "Brand Manager automation", "Every minute: plans TikTok videos for the next posting slots (topic discovery + research), queues them for the AI workers, sends finished videos to TikTok through the authorized flow, checks TikTok's processing status, collects analytics every 6 h",
                s.bm_tick_seconds, brand_tick, initial_delay_seconds=75, timeout_seconds=170),
        JobSpec("tradingos.lunch_bot", "Earn › Arbitrage › Lunch Bot (paper)", "Every minute: reads pump.fun's newest launches and their bonding curves on Solana, paper-buys launches with early momentum and closes them at graduation, target, stop or timeout at real on-chain prices; every 10 runs measures the curve-to-pool price gap of recent graduations. Never signs or sends a transaction",
                60, lunch_bot, initial_delay_seconds=90, timeout_seconds=55,
                own_lane=True),  # its own loop: its DB work runs in a thread, and behind the one-at-a-time lane it starved
        JobSpec("tradingos.autodelete", "Trading OS: main-chat tidy-up", "Every minute: deletes the bot's own messages in the main chat a few minutes after they were sent (Admin › Trading OS; 0 = off). Bot Chat and private chats are never touched",
                60, autodelete, initial_delay_seconds=50, timeout_seconds=50),
        JobSpec("tradingos.vortex_expire", "Trading OS: Vortex AI trade-check expiry", "Every 20 s: a /help <trade> check the private Vortex hasn't answered within 60 s gets the bot's own assessment instead (a late answer is then ignored)",
                20, vortex_expire, initial_delay_seconds=30, timeout_seconds=18),
        JobSpec("committee.outcomes", "Vortex AI Investment Committee: outcomes", "Every 15 min: what the market did 1 h / 4 h / 24 h / 7 d after each committee verdict, measured from the first Hyperliquid candle close after it (the public track record). Read-only, never trades",
                900, committee_outcomes, initial_delay_seconds=420, timeout_seconds=300),
        JobSpec("committee.llm_expire", "Vortex AI Investment Committee: model call expiry", "Every 30 s: committee LLM calls the private Vortex hasn't answered within 90 s are expired; those roles use the committee's own rules text",
                30, committee_llm_expire, initial_delay_seconds=45, timeout_seconds=25),
        JobSpec("committee.paper", "Vortex AI Investment Committee: paper book", "Every 5 min: books each finished LONG / SHORT committee run in the committee's PAPER book (risk-gate approved: a paper trade; rejected: kept with a hypothetical result) and replays the trades on real Hyperliquid candles (entry zone, stop first, TP1 half / TP2 rest, fees, slippage, real funding). Simulated only, never trades",
                300, committee_paper, initial_delay_seconds=480, timeout_seconds=240),
        JobSpec("tradingos.funding_alerts", "Earn › Funding Arb alerts", "Every 10 min: when a coin's best cross-venue funding spread, net of estimated taker fees on both legs, clears the threshold (Admin › Trading OS), posts the widest one to the publish chat; 24 h cooldown per coin unless the spread doubles, at most 4 a day, off unless turned on. Read-only, never trades",
                600, funding_alerts, initial_delay_seconds=240, timeout_seconds=120),
        JobSpec("brand.trends", "Brand Manager trend scan", "Every 30 min: reads today's headlines from crypto and finance outlets (CoinDesk, Cointelegraph, Decrypt, The Block, CNBC, MarketWatch, FT, BBC Business) and CoinGecko's most-searched coins, and counts which words are new or rising against the past 7 days, for Content Studio's topics and scripts",
                1800, brand_trends, initial_delay_seconds=120, timeout_seconds=120),
        JobSpec("invites.poll", "Invite Bot monitor", "Every 3 min: reads approved groups and private chats for activity, opt-ins and opt-outs; in Auto mode starts sending to people who asked",
                180, invites_poll, initial_delay_seconds=90, timeout_seconds=170),
    ]
    if s.intel_enabled:  # Terminal Intelligence Engine channel: OFF by default, and then not even registered (docs/intelligence/)
        async def intel_tick(ctx: JobContext) -> dict[str, Any]:
            from app.intel import router as intel_router

            out = await intel_router.tick(ctx.db, ctx.now, s)
            if s.intel_shadow_enabled:  # the semantic gate's shadow rows whose analysis landed (app/intel/gate): never changes a post
                from app.intel import gate

                out = {**out, "shadow": gate.refresh(ctx.db, ctx.now, s)}
            return out

        specs.append(JobSpec("intel.tick", "Intelligence: PC/cloud router", "Expire the PC worker's leases and answer what it didn't (Claude under the daily AI cap, else today's rules). Analysis only: never publishes",
                             s.intel_tick_seconds, intel_tick, initial_delay_seconds=30, timeout_seconds=300))
    elif s.intel_shadow_enabled:  # shadow only: analyses queued while intel was on still land on their rows
        async def intel_shadow(ctx: JobContext) -> dict[str, Any]:
            from app.intel import gate

            return gate.refresh(ctx.db, ctx.now, s)

        specs.append(JobSpec("intel.shadow", "Intelligence: semantic gate shadow", "Fills in what the shared semantic gate would have decided for the candidates both lanes judged, from finished analyses. Shadow only: never publishes, holds or rejects",
                             300, intel_shadow, initial_delay_seconds=60, timeout_seconds=120))
    if s.datasources_collect_enabled:  # Admin › Data Sources: sources added in Admin, collected when due. OFF by default (not registered)
        async def datasources_collect(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.datasources import collect

            return await asyncio.to_thread(collect.run_due, ctx.db, s)

        specs.append(JobSpec("datasources.collect", "Data Sources: scheduled collection", "Every minute: collects the sources added in Admin › Data Sources whose schedule is due (enabled, test passed, licence allows internal use) into Market Memory. Built-in sources keep their own jobs. Never publishes",
                             60, datasources_collect, initial_delay_seconds=120, timeout_seconds=300))
    if s.growth_collect_enabled:  # Growth Engine G0 Market Memory: OFF by default, and then not even registered (docs/growth/)
        async def growth_collect(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.growth import collectors

            return await asyncio.to_thread(collectors.collect, ctx.db, settings=s)

        specs.append(JobSpec("growth.collect", "Growth Engine: Market Memory", "Every 6 h: stores complete daily values from public, licence-cleared sources (Hyperliquid candles and funding, alternative.me Fear & Greed), rolls up the open-interest snapshots before their 35-day pruning and computes breadth. Idempotent; sources not cleared never run in production. Never publishes",
                             21600, growth_collect, initial_delay_seconds=600, timeout_seconds=3600, retry_failed_seconds=1800))
    if s.growth_enabled:  # Growth Engine G1 Originals queue: OFF by default
        async def growth_originals(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.growth import drafts

            from app.growth import performance

            out: dict[str, Any] = {"writer": drafts.apply_writer_results(ctx.db)}
            linked = performance.auto_link(ctx.db, ctx.now)  # G3: approved Originals the owner has posted, matched to their X post (no X read)
            if linked:
                out["linked"] = linked
            # once a day after 02:00 UTC, and once more on the day a new detector set (drafts.GENERATOR) is deployed
            if ctx.trigger == "manual" or (ctx.now.hour >= 2 and not drafts.generated_today(ctx.db, ctx.now)):
                out["generated"] = await asyncio.to_thread(drafts.generate, ctx.db, settings=s, now=ctx.now)
            return out

        specs.append(JobSpec("growth.originals", "Growth Engine: Originals drafts", "Hourly: once a day (after 02:00 UTC) runs the detectors over Market Memory and queues the best findings as drafts in Admin › X › Originals, with their numbers, calculation and chart; applies the writer's wording when it passes the figures gate. Approval only marks a draft approved: never publishes",
                             3600, growth_originals, initial_delay_seconds=1500, timeout_seconds=900))  # after growth.collect (600 s) has stored today
    if s.predictions_mode != "off":  # Price Chat Predictions (app/predictions): not even registered while the feature flag is off
        async def predictions_tick(ctx: JobContext) -> dict[str, Any]:
            from app.predictions import engine

            client = make_client(s, runtime.telegram.transport) if s.telegram_configured else None
            try:
                return await engine.tick(ctx.db, s, client, ctx.now)
            finally:
                if client is not None:
                    await client.aclose()

        specs.append(JobSpec("predictions.tick", "Price Chat Predictions", "Every minute: opens the daily (13:30 UTC) and weekly (Monday) "
                             "Bitcoin calls and posts them, keeps the vote count current, locks them, settles them from two matching reads of the "
                             "Hyperliquid daily close and writes Predictor XP (never rank or money XP). PREDICTIONS_MODE preview posts to the test chat only",
                             60, predictions_tick, initial_delay_seconds=90, timeout_seconds=240))
    if s.kiwi_reconnect_mode != "off":  # Kiwi Reconnect (app/community/reconnect.py): not even registered while off
        async def reconnect_tick(ctx: JobContext) -> dict[str, Any]:
            from app.community import reconnect

            client = make_client(s, runtime.telegram.transport) if s.telegram_configured else None
            try:
                return await reconnect.tick(ctx.db, s, client, ctx.now)
            finally:
                if client is not None:
                    await client.aclose()

        specs.append(JobSpec("community.reconnect", "Member Reconnect", "Every 5 minutes: at two random times a day inside the owner's windows, "
                             "picks one member of the community group who took part before but has been quiet for 14+ days and tags them once with "
                             "a friendly question (shadow: drafts only). Never the same person within 60 days; never a DM or a follow-up; opt-out "
                             "by button or /reconnect_off. Tracks replies and returns for 7 days",
                             300, reconnect_tick, initial_delay_seconds=240, timeout_seconds=120))
    if s.intel_investigate != "off":  # the investigation loop (app/intel/investigate): OFF by default, then not even registered
        async def intel_investigate(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.intel import investigate

            return await asyncio.to_thread(investigate.tick, ctx.db, s, ctx.now)

        specs.append(JobSpec("intel.investigate", "Investigations (shadow)", "Every 5 minutes: opens a case for each detected anomaly (discovery's "
                             "market and official-series findings once a day, official releases, the market lane's confirmed moves), then advances "
                             "up to six open cases: plan -> tool calls (official data, SEC filings, release calendars, Hyperliquid as internal "
                             "evidence) -> evidence -> catalyst rule -> every number recomputed from a fresh read -> a draft with its chart and "
                             "licence verdict for Admin review. Planner: the intel.think worker when one answers, else deterministic. Never publishes",
                             300, intel_investigate, initial_delay_seconds=600, timeout_seconds=600))
    if s.intel_wire != "off":  # the fast wire (app/intel/wirejobs): OFF by default, then not even registered
        from app.intel import wirejobs

        specs += wirejobs.specs(s)
    if s.growth_history_enabled:  # long history (app/growth/longhistory): OFF by default, then not even registered
        async def growth_history(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.growth import longhistory

            return await asyncio.to_thread(longhistory.collect, ctx.db, settings=s)

        specs.append(JobSpec("growth.history", "Market Memory: long history", "Once a day: official exchange rates, yields, commodity prices, positioning and company results, 10 to 60 "
                             "years back, from their own publishers", 86400, growth_history, initial_delay_seconds=900, timeout_seconds=3600, retry_failed_seconds=3600, own_lane=True))
    if s.originals_discovery != "off":  # X originals discovery (app/growth/discovery): OFF by default, then not even registered
        async def growth_discovery(ctx: JobContext) -> dict[str, Any]:
            import asyncio

            from app.growth import discovery

            day = ctx.now.date().isoformat()
            if ctx.trigger != "manual" and (ctx.now.hour < 3 or discovery.LAST_RUN.get("day") == day):
                return {"skipped": "once a day, after 03:00 UTC"}
            discovery.LAST_RUN["day"] = day
            return await asyncio.to_thread(discovery.run_job, ctx.db, s, ctx.now)

        specs.append(JobSpec("growth.discovery", "Originals discovery", "Hourly: once a day (after 03:00 UTC) reads public-domain primary data (FRED public-domain series, U.S. Treasury, SEC EDGAR filings), runs every detector, the fact gate, the originality rubric and the licence gate, and ranks a slate of original stories. shadow: the slate stays in this result; slate: the best are queued in Admin › X › Originals for approval. Never publishes",
                             3600, growth_discovery, initial_delay_seconds=1800, timeout_seconds=1800))
    if s.growth_center_mode == "on":  # Growth Center, measurement only (app/growth_center): not even registered while off
        async def growth_center_tick(ctx: JobContext) -> dict[str, Any]:
            from app.growth_center import service as gc

            return gc.tick(ctx.db, ctx.now)  # no Telegram client: this job cannot send anything

        specs.append(JobSpec("growth_center.tick", "Growth Center (measurement only)", "Every hour: forgets yesterday's website visitor keys "
                             "and their salt, refreshes the lessons drawn from first-party numbers (fixed rules, no AI) and gives the before/after "
                             "verdict of lessons marked as applied. Never sends a message; never changes XP, ranks, rewards or money",
                             3600, growth_center_tick, initial_delay_seconds=300, timeout_seconds=300))
    if s.gummy_life_mode != "off":  # GUMMY Life Support (app/gummy_game): not even registered while off
        async def gummy_life_tick(ctx: JobContext) -> dict[str, Any]:
            from app.gummy_game import service as gummy_life

            client = make_client(s, runtime.telegram.transport) if s.telegram_configured else None
            try:
                return await gummy_life.tick_job(ctx.db, client, s)
            finally:
                if client is not None:
                    await client.aclose()

        specs.append(JobSpec("community.gummy_life", "GUMMY Life Support", "Every minute: time passes for the community's shared GUMMY "
                             "(hunger, mood, random events, the daily boss and mission; nothing happens 00:00-07:00 Dubai) and the one game "
                             "message in the group is brought up to date. Never posts a new message",
                             60, gummy_life_tick, initial_delay_seconds=75, timeout_seconds=50))
    if s.baked_life_mode != "off":  # BAKED (the same game, his own state): not even registered while off. "earn." jobs run on production
        specs.append(JobSpec("earn.baked", "BAKED page: market sampler", "Read BAKED's live DEX figures and keep one price point a minute (24 h)", 60,
                             earn_baked, initial_delay_seconds=50, timeout_seconds=30))
        specs.append(JobSpec("earn.baked_trades", "BAKED buys and sells: reactions", "Every minute: new BAKED swaps on Solana with his reaction, in "
                             "BAKED_TRADES_CHAT; more than 3 in a minute become one message. Off while the chat is empty or the launch check hasn't passed",
                             60, earn_baked_trades, initial_delay_seconds=85, timeout_seconds=55))
        specs.append(JobSpec("earn.baked_life", "BAKED: the game", "Every minute: time passes for the community's BAKED, his story, his game message. "
                             "Live posts nothing until the launch check (token, market, Telegram rights) passes", 60, baked_life_tick,
                             initial_delay_seconds=100, timeout_seconds=55))
    if s.gummy_welcome_mode != "off":  # GUMMY Welcome payouts (app/members/gummy_welcome.py): not even registered while off
        async def gummy_payouts(ctx: JobContext) -> dict[str, Any]:
            import asyncio as _aio

            from app.alerts import notify_owner
            from app.members import gummy_welcome

            out = await _aio.to_thread(gummy_welcome.payouts, ctx.db, s)
            for text in out.pop("alerts", []):
                await notify_owner(ctx.db, "gummy_welcome.payouts", text, settings=s)
            return out

        specs.append(JobSpec("community.gummy_welcome", "GUMMY welcome payouts", "Every 2 minutes, only once distribution is activated: "
                             "confirms sent payouts, approves clean claims (flagged ones wait in Admin), and sends 100 GUMMY from the campaign "
                             "wallet to each approved claim's verified wallet, within the daily cap. Recorded before sending, so never paid twice",
                             120, gummy_payouts, initial_delay_seconds=150, timeout_seconds=110))
    for spec in specs:
        spec.describe = JOB_SUMMARIES.get(spec.name)
    if s.games_removed:  # owner 2026-12-29: the GUMMY/BAKED games are removed; their market samplers and trade posts with them
        specs = [j for j in specs if not j.name.startswith(("earn.gummy", "earn.baked", "community.gummy"))]
    return specs


# --- plain-English activity lines for finished jobs (only when something actually happened) -------------
# Jobs that already log their own result (Telegram/X reading, summaries, memories, opportunities) are not listed.


def _n(result: dict[str, Any], key: str) -> int:
    value = result.get(key)
    return int(value) if isinstance(value, (int, float)) else 0


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _x_opps(r: dict[str, Any]) -> tuple[str, str] | None:
    if not _n(r, "screened"):
        return None
    return "x_posts_analysed", (
        f"Screened {_plural(_n(r, 'screened'), 'X post')}: {_n(r, 'relevant')} relevant, "
        f"{_plural(_n(r, 'created'), 'new opportunity', 'new opportunities')}"
    )


JOB_SUMMARIES: dict[str, Callable[[dict[str, Any]], tuple[str, str] | None]] = {
    "community.process": lambda r: (
        "telegram_messages_processed",
        f"Processed {_plural(_n(r, 'processed'), 'Telegram message')} ({_plural(_n(r, 'questions'), 'question')}, {_plural(_n(r, 'new_topics'), 'new topic')})",
    ) if _n(r, "processed") else None,
    "community.topics": lambda r: ("topics_detected", f"{_plural(_n(r, 'newly_active'), 'topic')} became active") if _n(r, "newly_active") else None,
    "x.opportunities": _x_opps,
    "cross.signals": lambda r: ("cross_signals_detected", f"Detected {_plural(_n(r, 'new'), 'new cross-platform signal')}") if _n(r, "new") else None,
    "topic.merges": lambda r: ("merge_suggested", f"Suggested {_plural(_n(r, 'suggested'), 'possible topic merge')}") if _n(r, "suggested") else None,
    "system.backup": lambda r: ("database_backed_up", r["summary"]) if r.get("summary") else None,
    "system.restore_test": lambda r: ("backup_restore_tested", r["summary"]) if r.get("summary") else None,
}
