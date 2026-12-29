"""Telegram → raw messages. Allow-list enforced here; nothing else reaches the database."""

import asyncio
import logging
import time
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.connectors.state import get_connector_state
from app.models.enums import Platform
from app.models.telegram import TelegramBotState, TelegramMessage, TelegramSource
from app.telegram.client import TelegramBotClient
from app.telegram.errors import MalformedUpdateError, TelegramError, TelegramRateLimitError, TelegramUnavailableError
from app.telegram.parser import MembershipChange, ParsedMessage, parse_update
from app.telegram.state import TelegramRuntime

logger = logging.getLogger(__name__)

MAX_BATCHES_PER_SYNC = 10  # 10 × 100 updates; the next run continues from the saved offset
# getUpdates failing for a moment (TG-4): a 429 is waited out (up to MAX_RETRY_AFTER s), a 5xx / network error retried after
# 1, 2, 4, 8 s; only after TRANSIENT_RETRIES in a row does the job fail (and telegram.ingest backs off at most 60 s, jobs.py)
TRANSIENT_RETRIES, TRANSIENT_BACKOFF, TRANSIENT_BACKOFF_MAX, MAX_RETRY_AFTER = 5, 1.0, 8.0, 30.0


@dataclass(slots=True)
class SyncReport:
    updates: int = 0
    stored: int = 0
    edited: int = 0
    duplicates: int = 0
    ignored_unauthorised: int = 0
    ignored_disabled: int = 0
    ignored_other: int = 0
    malformed: int = 0
    sources: set[int] = field(default_factory=set)

    def as_dict(self) -> dict[str, int]:
        return {
            "updates": self.updates,
            "stored": self.stored,
            "edited": self.edited,
            "duplicates": self.duplicates,
            "ignored_unauthorised": self.ignored_unauthorised,
            "ignored_disabled": self.ignored_disabled,
            "ignored_other": self.ignored_other,
            "malformed": self.malformed,
        }


def looks_like_unsigned_group_id(chat_id: int) -> bool:
    """Telegram group / supergroup ids are negative (-100xxxxxxxxxx). A positive id of that shape is almost
    certainly the same chat typed without its minus sign: as entered it never matches, so nothing is ingested."""
    s = str(chat_id)
    return chat_id > 0 and s.startswith("100") and len(s) >= 13


def repair_source_ids(db: Session) -> int:
    """Fix allow-list entries saved without the minus sign (see above). Returns how many were repaired."""
    fixed = 0
    for source in db.scalars(select(TelegramSource)):
        if looks_like_unsigned_group_id(source.chat_id) and db.scalar(
                select(TelegramSource.id).where(TelegramSource.chat_id == -source.chat_id)) is None:
            logger.warning("Telegram source %s was saved without its minus sign; using %s", source.chat_id, -source.chat_id)
            if source.display_name == str(source.chat_id):
                source.display_name = str(-source.chat_id)
            source.chat_id = -source.chat_id
            fixed += 1
    if fixed:
        db.commit()
    return fixed


def get_bot_state(db: Session) -> TelegramBotState:
    state = db.scalar(select(TelegramBotState).limit(1))
    if state is None:
        state = TelegramBotState()
        db.add(state)
        db.flush()
    return state


class TelegramIngestor:
    _mutes_lifted = False  # see _moderate

    def __init__(self, db: Session, client: TelegramBotClient, runtime: TelegramRuntime) -> None:
        self.db = db
        self.client = client
        self._confirm: list[tuple[int, dict]] = []  # (private chat id, question) of valid website sign-ins this sync
        self._secrets: list[tuple[int, int, int, bool]] = []  # (chat, message, author, in a group?) that looked like a key or seed phrase
        self._owner_links: list[tuple[int, int, str]] = []  # (chat id, user id, code): the owner linking alerts from Admin
        self._crew: list[tuple[int, int, str, bool]] = []  # (chat id, user id, code, is_bot): "Invite your crew" Start presses
        self._wk_updates: list[dict] = []  # Worker System: community join updates seen in this batch
        self._wk_starts: list[tuple[int, int, str, str | None, bool]] = []  # Worker System: (chat, user, code, username, is_bot)
        self._welcome: dict[int, list[str]] = {}  # signal group chat id -> names of people who just joined it
        self._captcha_joins: list[tuple[int, int, str, int | None]] = []  # group captcha: people who just joined the community
        self._pin_lines: list[tuple[int, int, str, int]] = []  # Predictions: "bot pinned a message" lines (chat, line id, @name, pinned id)
        self._moderation: list[tuple] = []  # group rules (app/telegram/moderation.py): admin commands and messages with links
        self._spam: list[tuple] = []  # spam guard (app/telegram/spamguard.py): (chat, user, message, text, links) from the GUMMY/BAKED groups
        self._commands: list[tuple[int, int, str, bool, int | None]] = []  # Trading OS: (chat, user, "/cmd args", in a group?, message id)
        self._followups: list[tuple[int, int, str, int, int]] = []  # Vortex trade checks: (chat, user, text, message id, replied-to id)
        self._kiwi_inputs: list[tuple[int, int, str, object]] = []  # Kiwi AI services: (private chat, user, text, document), never stored
        self._comedy_replies: list[tuple[int, int, int]] = []  # (group, user, replied-to message)
        self._gw_starts: list[tuple] = []  # (private chat, user[, ggfriend|ggforget])  # GUMMY Welcome: (private chat, user) who opened t.me/<bot>?start=gw
        self._gw_msgs: list[tuple[int, int, int, str]] = []  # GUMMY Welcome: (group chat, user, message id, text) stored this batch
        self.runtime = runtime

    async def verify(self) -> TelegramBotState:
        """Check the token and record the bot's identity."""
        me = await self.client.get_me()
        state = get_bot_state(self.db)
        state.bot_id = me.get("id")
        state.bot_username = me.get("username")
        state.bot_name = me.get("first_name")
        # getMe tells us whether privacy mode is off (needed to read ordinary group messages).
        conn = get_connector_state(self.db, Platform.TELEGRAM)
        conn.capabilities = {
            **(conn.capabilities or {}),
            "can_read_all_group_messages": me.get("can_read_all_group_messages"),
            "can_join_groups": me.get("can_join_groups"),
        }
        conn.account_external_id = str(me.get("id")) if me.get("id") is not None else None
        conn.account_username = me.get("username")
        self.db.commit()
        return state

    async def sync(self, long_poll_seconds: int = 0, listen_seconds: float = 0.0) -> SyncReport:
        """One pass. With `listen_seconds` it keeps long-polling for that long and handles each batch the moment it arrives
        (a command is answered within about a second), instead of returning after the first batch and leaving a gap until
        the scheduler's next run."""
        report = SyncReport()
        state = get_bot_state(self.db)
        if state.bot_id is None:
            self.db.commit()  # (a first run creates the state row)
            await self.verify()
            state = get_bot_state(self.db)
        until = time.monotonic() + listen_seconds
        transient, retry_wait = 0, 0.0  # transient getUpdates failures in a row, and the seconds spent waiting them out

        for batch in range(MAX_BATCHES_PER_SYNC if not listen_seconds else 100_000):
            offset = state.last_update_id + 1 if state.last_update_id is not None else None
            remaining = until - time.monotonic()
            wait = long_poll_seconds if batch == 0 else (max(1, min(long_poll_seconds, int(remaining))) if remaining >= 1 else 0)
            # the long poll waits up to `wait` seconds: whatever the last batch's handlers wrote is saved first, so no
            # write transaction (SQLite's single write lock) is held while Telegram has nothing to say. In a worker thread: the
            # listener runs beside the other jobs (AR-3), so if one of them holds the write lock, the event loop (and that job)
            # keeps running while this waits, instead of both stalling until SQLite's busy timeout
            await asyncio.to_thread(self.db.commit)
            try:
                updates = await self.client.get_updates(offset, timeout=wait)
                transient = 0
            except (TelegramRateLimitError, TelegramUnavailableError) as exc:
                # a short rate limit, a 5xx or a network blip: wait it out here and keep listening, instead of failing the job
                # (which backs off and leaves the bot silent for minutes) (TG-4)
                transient += 1
                limited = isinstance(exc, TelegramRateLimitError)
                pause = float(exc.retry_after) if limited else min(TRANSIENT_BACKOFF * 2 ** (transient - 1), TRANSIENT_BACKOFF_MAX)
                if transient > TRANSIENT_RETRIES or pause > MAX_RETRY_AFTER or retry_wait + pause > 2 * MAX_RETRY_AFTER:
                    raise  # a long outage: the job fails and the scheduler retries (it stays inside the job's time limit)
                retry_wait += pause
                logger.warning("Telegram getUpdates: %s; retrying in %.0fs (%d of %d)", exc, pause, transient, TRANSIENT_RETRIES)
                await asyncio.sleep(pause)
                continue
            if not updates:
                await self._captcha()  # group captcha: time running out needs no update to arrive
                if until - time.monotonic() >= 1:
                    continue  # nothing yet: keep listening until this pass's time is up
                break
            # storing the batch is plain database work: done in a worker thread for the same reason as the commit above
            access_updates = await asyncio.to_thread(self._store_batch, updates, report, state, batch == 0)
            await self._captcha()  # group captcha first: a new member is muted before anything else happens
            await self._delete_secrets()
            await self._moderate()
            await self._spamguard()
            await self._send_confirmations()
            await self._crew_starts()
            await self._link_owner()
            await self._workers()
            await self._welcomes()
            await self._gummy_welcome()
            await self._predictions_pin_lines()
            await self._poll_answers([u["poll_answer"] for u in access_updates if "poll_answer" in u])
            await self._gummy_reactions([u["message_reaction"] for u in access_updates if "message_reaction" in u])
            await self._pulse_reaction_counts([u["message_reaction_count"] for u in access_updates if "message_reaction_count" in u])
            await self._private_group([u for u in access_updates if "callback_query" not in u and "poll_answer" not in u
                                       and "message_reaction" not in u and "message_reaction_count" not in u])
            from app.members.auth import TELEGRAM_CONFIRM_PREFIX

            from app.community import captcha

            cbs = [u["callback_query"] for u in access_updates if "callback_query" in u]
            await self._captcha_answers([c for c in cbs if str(c.get("data") or "").startswith(captcha.PREFIX)])
            cbs = [c for c in cbs if not str(c.get("data") or "").startswith(captcha.PREFIX)]
            await self._sign_in_answers([c for c in cbs if str(c.get("data") or "").startswith(TELEGRAM_CONFIRM_PREFIX)])
            await self._trading_os([c for c in cbs if not str(c.get("data") or "").startswith(TELEGRAM_CONFIRM_PREFIX)])
            await self._kiwi_services()
            if len(updates) < 100 and until - time.monotonic() < 1:
                break

        await asyncio.to_thread(self._finish, report)  # a write like the batch's: in a worker thread (see above)
        return report

    def _finish(self, report: SyncReport) -> None:
        now = utcnow()
        state = get_bot_state(self.db)
        state.status = "connected"
        state.last_sync_at = now
        state.last_success_at = now
        state.last_error = None
        state.ignored_updates += report.ignored_unauthorised
        for source in self.db.scalars(select(TelegramSource).where(TelegramSource.enabled.is_(True))):
            source.last_sync_at = now
            if source.id in report.sources:
                source.last_error = None
        self.db.commit()

    def _store_batch(self, updates: list, report: SyncReport, state: TelegramBotState, first: bool) -> list[dict]:
        """Store one getUpdates batch and save the new offset with it (one short write transaction). Returns the updates
        handled after the commit (buttons, joins). Runs in a worker thread (see sync); nothing here awaits."""
        if first:
            repair_source_ids(self.db)
        sources = {s.chat_id: s for s in self.db.scalars(select(TelegramSource))}
        max_update_id = state.last_update_id or 0
        stored_before = report.stored  # `report` adds up every batch of this pass
        access_updates: list[dict] = []  # VIP Trading Bot private group: join requests and joins/leaves
        try:
            from app.community import captcha
            from app.config.settings import get_settings

            from app.partners import registry as partners_registry

            # joins are read while the captcha is on, or while the partners welcome is on (it welcomes on join when the captcha is off)
            cgroup = (captcha.group_username(get_settings())
                      if captcha.enabled(get_settings()) or partners_registry.welcome_mode() != "off" else "")
            for update in updates:
                report.updates += 1
                if cgroup:
                    self._captcha_joins.extend(captcha.joiners(update, cgroup))
                uid = update.get("update_id") if isinstance(update, dict) else None
                if isinstance(uid, int):
                    max_update_id = max(max_update_id, uid)
                if isinstance(update, dict) and "callback_query" in update:
                    access_updates.append(update)  # Trading OS signal buttons (handled after the commit)
                    report.ignored_other += 1
                    continue
                if isinstance(update, dict) and "message_reaction" in update:
                    access_updates.append(update)  # GUMMY Life: a reaction on the game message (handled after the commit); never stored
                    report.ignored_other += 1
                    continue
                if isinstance(update, dict) and "message_reaction_count" in update:
                    access_updates.append(update)  # Telegram Pulse: reaction totals on our channel's posts (after the commit); never stored
                    report.ignored_other += 1
                    continue
                if isinstance(update, dict) and "poll_answer" in update:
                    access_updates.append(update)  # Predictions' native polls (handled after the commit); never stored as content
                    report.ignored_other += 1
                    continue
                if isinstance(update, dict) and ("chat_join_request" in update or "chat_member" in update):
                    access_updates.append(update)  # never stored as community content
                    if "chat_member" in update:
                        self._wk_updates.append(update)  # Worker System: joins through a worker's invite link
                    report.ignored_other += 1
                    continue
                try:
                    self._handle(update, sources, report)
                except SQLAlchemyError:
                    raise
                except Exception as exc:  # noqa: BLE001 - one odd update must not block every later one
                    # Its offset is still acknowledged below: re-raising would re-deliver (and fail on) it every run.
                    report.malformed += 1
                    logger.warning("Skipping Telegram update %s that could not be handled (%s)", uid, type(exc).__name__)
            # Messages and the new offset are committed together: if this fails, nothing
            # is acknowledged, Telegram re-delivers, and the unique key prevents duplicates.
            state.last_update_id = max_update_id
            state.total_ingested += report.stored - stored_before
            self.db.commit()
        except SQLAlchemyError:
            self.db.rollback()
            raise
        return access_updates

    def _handle(self, update: object, sources: dict[int, TelegramSource], report: SyncReport) -> None:
        if isinstance(update, dict) and (update.get("message") or {}).get("pinned_message") and ((update.get("message") or {}).get("from") or {}).get("is_bot"):
            m = update["message"]  # a bot pinned something: if it's our daily call, its service line is removed after the commit
            try:
                self._pin_lines.append((int(m["chat"]["id"]), int(m["message_id"]), str(m["chat"].get("username") or ""),
                                        int(m["pinned_message"].get("message_id") or 0)))
            except (KeyError, TypeError, ValueError):
                pass
        if isinstance(update, dict) and (update.get("message") or {}).get("new_chat_members"):
            self._wk_updates.append(update)  # Worker System: who joined the community (after the commit)
        joined = new_members_in_signal_group(update, self._signal_group())
        if joined:
            chat_id, names = joined
            self._welcome.setdefault(chat_id, []).extend(names)  # one welcome per batch, after the commit
        try:
            parsed = parse_update(update)  # type: ignore[arg-type]
        except MalformedUpdateError as exc:
            report.malformed += 1
            logger.warning("Skipping malformed Telegram update: %s", exc)
            return

        if parsed is None:
            report.ignored_other += 1
            return

        # a private key or recovery phrase is never stored, never answered as a command, and deleted from the chat at once
        if isinstance(parsed, ParsedMessage) and parsed.author_id and not parsed.author_is_bot and parsed.text:
            from app.tradingos.tgtrade import looks_secret

            if looks_secret(parsed.text, private=parsed.chat.chat_type == "private"):
                self._secrets.append((parsed.chat.chat_id, parsed.message_id, parsed.author_id, parsed.chat.chat_type != "private"))
                report.ignored_other += 1
                return

        if self._member_sign_in(parsed):
            report.ignored_other += 1  # a website sign-in; never stored as a message
            return
        if (isinstance(parsed, ParsedMessage) and parsed.author_id and not parsed.author_is_bot and not parsed.as_group
                and not parsed.channel_post and not parsed.automatic_forward and parsed.chat.chat_id not in sources):
            from app.config.settings import get_settings
            from app.telegram import spamguard

            if spamguard.guarded(get_settings(), parsed.chat):  # checked after the commit; nothing from these groups is stored
                self._spam.append((parsed.chat.chat_id, parsed.author_id, parsed.message_id, parsed.text or "", tuple(parsed.link_urls)))
        # rule 5 (links, hidden text links included) and banned words, on EVERY group message: commands and edits too (QA 12-08:
        # "/airdrop claim at <link>", or "/gm" edited into a link, used to skip the check). A command in such a message is held and
        # runs only if its author turns out to be exempt (a group admin, checked after the commit); otherwise it's deleted unanswered.
        to_commands, to_moderation = self._commands.append, self._moderation.append
        breach = self._rule_breach(parsed, sources)
        if breach is not None:
            held: list[tuple[str, tuple]] = []
            self._moderation.append(breach + (held,) if breach[0] != "delete" else breach)
            to_commands, to_moderation = (lambda x: held.append(("cmd", x))), (lambda x: held.append(("mod", x)))
        fc = None
        # an anonymous admin / a post as the group or channel comes "from" Telegram's stand-in bot: in a group it may use the
        # public market commands (never linked to a member; account and trading commands stay private, see bot.handle_command)
        anonymous = isinstance(parsed, ParsedMessage) and parsed.author_is_anonymous and parsed.chat.chat_type != "private"
        # a channel's own post or its automatic forward into the discussion group is nobody's command (TG-6)
        person = (isinstance(parsed, ParsedMessage) and (not parsed.author_is_bot or anonymous) and parsed.author_id
                  and not parsed.channel_post and not parsed.automatic_forward)
        if person:
            from app.tradingos.bot import fc_command

            fc = fc_command(parsed.text)  # "fc gold": a plain-text price request, as another price bot takes them
        if (person and not fc and parsed.chat.chat_type == "private" and not parsed.edited and parsed.text.strip()
                and not parsed.text.strip().startswith("/") and self._pulse_awaiting(parsed.author_id)):
            # Telegram Pulse: the owner sent a bare /pulse, so this next private message is the headline or link (answered after the commit)
            to_commands((parsed.chat.chat_id, parsed.author_id, "/pulse " + parsed.text.strip()[:400], False,
                         getattr(parsed, "message_id", None), parsed.chat.username, parsed.author_name))
            report.ignored_other += 1
            return
        if (person and not fc and parsed.chat.chat_type == "private" and not parsed.edited and (parsed.text.strip() or parsed.document)
                and not parsed.text.strip().startswith("/") and self._kiwi_awaiting(parsed.author_id)):
            # Kiwi AI services (app/kiwi/flows.py): the person is inside AI Assistant / Company Research / Images / Audio / Documents,
            # so this private message (or the file they sent) is its input (handled after the commit; never stored as a message)
            self._kiwi_inputs.append((parsed.chat.chat_id, parsed.author_id, parsed.text.strip()[:4000], parsed.document))
            report.ignored_other += 1
            return
        if person and parsed.chat.chat_type == "private" and parsed.text.strip().startswith("/"):
            self._kiwi_leave(parsed.author_id)  # any /command leaves a Kiwi AI service (and forgets its chat)
        if person and (fc or parsed.text.strip().startswith("/")):
            from app.tradingos.bot import PUBLIC, is_ours

            if parsed.edited:  # an edited command was answered (or refused) when it was sent: never run it again (TG-5)
                report.ignored_other += 1
                return
            group = parsed.chat.chat_type != "private"
            word = (fc or parsed.text.strip()).split()[0].split("@")[0].lower()
            from app.telegram import moderation

            if group and word in moderation.COMMANDS:  # /warn, /unmute, /strikes: only in the allow-listed groups, handled after the commit
                # only an anonymous admin (posting as the group itself) skips the admin check; posting as a channel never does
                if parsed.chat.chat_id in sources and is_ours(parsed.text, get_bot_state(self.db).bot_username) and not parsed.edited:
                    to_moderation(("cmd", parsed.chat.chat_id, parsed.author_id, parsed.as_group, word, parsed.text.split()[1:],
                                   parsed.reply_author_id, parsed.reply_author_name, parsed.reply_to_message_id, parsed.message_id))
                report.ignored_other += 1
                return
            # groups: only the allow-listed ones and the bot's own (signal group, VIP group); anywhere else the message is
            # discarded below like any other from a chat that isn't on the allow-list (TG-6)
            if ((fc or not group or is_ours(parsed.text, get_bot_state(self.db).bot_username)) and (not anonymous or word in PUBLIC)
                    and (not group or self._answers_in(parsed.chat, sources)
                         or (word in ("/baked", "/league", "/help", "/rules") and self._bakeds_group(parsed.chat))
                         or (word in ("/gummy", "/league", "/help", "/rules") and self._bakeds_group(parsed.chat, "gummy_life")))):  # game groups' menus (2026-12-08)
                logger.info("Bot command received: %s in %s chat %s%s (update %s)", "fc" if fc else word, "a group" if group else "a private",
                            parsed.chat.chat_id if group else "-", " from an anonymous admin / the group" if anonymous else "", parsed.update_id)
                said = (fc or parsed.text.strip())[:400]
                if word == "/enter" and parsed.reply_text:  # replying to a signal card: its number is the signal to enter
                    from app.tradingos.tgtrade import signal_from

                    number = signal_from([], parsed.reply_text)
                    if number is not None:
                        said = f"/enter #{number}"
                to_commands((parsed.chat.chat_id, parsed.author_id, said, group,
                             getattr(parsed, "message_id", None), parsed.chat.username, parsed.author_name))  # answered after the commit
                report.ignored_other += 1  # a command to the bot; never stored as a message
                return
        if breach is not None:  # deleted after the commit (admins exempt); never stored
            report.ignored_other += 1
            return
        if (isinstance(parsed, ParsedMessage) and not parsed.author_is_bot and parsed.author_id and parsed.reply_to_message_id
                and not parsed.edited and parsed.text.strip()):
            from app.tradingos import assist

            if assist.is_reply_to_check(self.db, parsed.chat.chat_id, parsed.reply_to_message_id):  # a follow-up to a trade check
                self._followups.append((parsed.chat.chat_id, parsed.author_id, parsed.text.strip()[:assist.MAX_QUESTION],
                                        parsed.message_id, parsed.reply_to_message_id))  # answered after the commit
            elif parsed.chat.chat_type != "private":
                # counted after the commit if it answers the comedy desk (app/gummy_game/comedy.py); the text isn't kept
                self._comedy_replies.append((parsed.chat.chat_id, parsed.author_id, parsed.reply_to_message_id))

        source = sources.get(parsed.chat.chat_id)
        if isinstance(parsed, MembershipChange):
            if source is None:
                self.runtime.note_unauthorised(parsed.chat, bot_status=parsed.status, message=False)
            report.ignored_other += 1
            return

        if source is None:
            # Not on the allow-list: discard the message; remember only that the chat exists.
            self.runtime.note_unauthorised(parsed.chat)
            report.ignored_unauthorised += 1
            return
        if not (source.enabled and source.ingestion_enabled):
            report.ignored_disabled += 1
            return

        self._store(source, parsed, report)
        if (isinstance(parsed, ParsedMessage) and parsed.chat.chat_type in ("group", "supergroup") and parsed.author_id and not parsed.author_is_bot
                and not parsed.automatic_forward and not parsed.channel_post and not parsed.as_group and not parsed.as_channel and not parsed.edited):
            self._gw_msgs.append((parsed.chat.chat_id, parsed.author_id, parsed.message_id, parsed.text))  # GUMMY Welcome (after the commit)

    def _rule_breach(self, parsed: object, sources: dict[int, TelegramSource]) -> tuple | None:
        """The group rule a message breaks, as a moderation item (handled after the commit), or None. Only in the allow-listed groups;
        never a channel's own post or its automatic copy (777000, linked discussion group), never the group itself (anonymous admins),
        never another bot. A member posting as their own channel has no warnings to give: the message is only deleted."""
        if not isinstance(parsed, ParsedMessage):
            return None
        source = sources.get(parsed.chat.chat_id)
        if not (source is not None and source.enabled and parsed.chat.chat_type in ("group", "supergroup") and parsed.author_id
                and not parsed.automatic_forward and not parsed.channel_post and not parsed.as_group and (not parsed.author_is_bot or parsed.as_channel)):
            return None
        from app.telegram import moderation

        seen = "\n".join((parsed.text, *parsed.link_urls))  # hidden links (text_link entities) count like visible ones
        if not moderation.LINKS_ALLOWED and moderation.links_in(seen, get_bot_state(self.db).bot_username):
            kind = "link"
        elif moderation.banned_in(parsed.text):  # banned words (owner, 2026-12-01): deleted like a link, a warning recorded
            kind = "word"
        else:
            return None
        if parsed.as_channel:
            return ("delete", parsed.chat.chat_id, parsed.message_id)
        return (kind, parsed.chat.chat_id, parsed.author_id, parsed.author_name, parsed.message_id, seen)

    def _kiwi_awaiting(self, user_id: int) -> bool:
        try:
            from app.kiwi import flows

            return flows.awaiting(int(user_id))
        except Exception:  # noqa: BLE001 - never stops a message from being handled
            return False

    def _kiwi_leave(self, user_id: int) -> None:
        try:
            from app.kiwi import flows

            flows.leave(int(user_id))
        except Exception:  # noqa: BLE001
            pass

    async def _kiwi_services(self) -> None:
        """Kiwi AI services: the inputs seen in this batch, after its commit (app/kiwi/flows.py). The text is never logged."""
        from app.kiwi import flows

        pending, self._kiwi_inputs = self._kiwi_inputs, []
        for chat_id, user_id, text, document in pending:
            try:
                if document is not None:
                    await flows.handle_document(self.db, self.client, chat_id, user_id, document, text)
                else:
                    await flows.handle_text(self.db, self.client, chat_id, user_id, text)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Vortex AI service input not handled (%s)", type(exc).__name__)

    def _pulse_awaiting(self, user_id: int) -> bool:
        try:
            from app.pulse import command as pulse_command

            return pulse_command.awaiting(self.db, int(user_id), utcnow())
        except Exception:  # noqa: BLE001 - never stops a message from being handled
            return False

    def _member_sign_in(self, parsed: object) -> bool:
        """'/start pc_<code>' sent privately to the bot from a Price Chat website sign-in link. Only who pressed Start
        (Telegram user id, @username, name) is used. A valid code gets one Yes / No question back (after the commit);
        only that person's [Yes] completes the sign-in (see _sign_in_answers)."""
        from app.members.auth import TELEGRAM_CODE_PREFIX, telegram_seen_start

        if not isinstance(parsed, ParsedMessage) or parsed.chat.chat_type != "private" or parsed.author_is_bot or not parsed.author_id:
            return False
        parts = parsed.text.strip().split(maxsplit=1)
        from app.members.crew import START_PREFIX

        from app.alerts import OWNER_LINK_PREFIX

        if len(parts) == 2 and parts[0] == "/start" and parts[1].startswith(OWNER_LINK_PREFIX):
            self._owner_links.append((parsed.chat.chat_id, parsed.author_id, parts[1][len(OWNER_LINK_PREFIX):][:32]))
            return True  # Admin's "Link my Telegram" for owner alerts (answered after the commit); never stored as a message
        if len(parts) == 2 and parts[0] == "/start" and parts[1].startswith(START_PREFIX):
            self._crew.append((parsed.chat.chat_id, parsed.author_id, parts[1][len(START_PREFIX):][:24], parsed.author_is_bot))
            return True  # a friend's invite (answered after the commit); never stored as a message
        from app.workers.service import START_PREFIX as WK_PREFIX

        if len(parts) == 2 and parts[0] == "/start" and parts[1].startswith(WK_PREFIX):
            self._wk_starts.append((parsed.chat.chat_id, parsed.author_id, parts[1][len(WK_PREFIX):][:24], parsed.chat.username, parsed.author_is_bot))
            return True  # a Worker's invite link (answered after the commit); never stored as a message
        from app.members.gummy_welcome import START as GW_START

        if len(parts) == 2 and parts[0] == "/start" and parts[1] == GW_START:
            self._gw_starts.append((parsed.chat.chat_id, parsed.author_id))
            return True
        from app.gummy_game import ads

        if len(parts) == 2 and parts[0] == "/start" and ads.START.match(parts[1]) and ads.mode() != "off":
            self._gw_starts.append((parsed.chat.chat_id, parsed.author_id, parts[1]))
            return True  # a Telegram Ads campaign link (answered after the commit); never stored as a message
        if len(parts) == 2 and parts[0] == "/start" and parts[1] in ("ggfriend", "ggforget", "bkfriend", "bkforget", "gggoals", "bkgoals", "ggmenu", "bkmenu", "league"):
            self._gw_starts.append((parsed.chat.chat_id, -parsed.author_id if parts[1].endswith("forget") else parsed.author_id, parts[1]))
            return True  # the GUMMY welcome card (answered after the commit); never stored as a message
        if len(parts) != 2 or parts[0] != "/start" or not parts[1].startswith(TELEGRAM_CODE_PREFIX):
            return False
        question = telegram_seen_start(self.db, parts[1][len(TELEGRAM_CODE_PREFIX):], parsed.author_id, parsed.chat.username, parsed.author_name)
        if question:
            self._confirm.append((parsed.chat.chat_id, question))
        return True

    async def _delete_secrets(self) -> None:
        """Deletes each message that looked like a private key or a recovery phrase, and tells its author privately why. In a
        group the bot needs the right to delete messages; without it, the warning still goes out."""
        from app.tradingos.tgtrade import SECRET_WARNING

        pending, self._secrets = self._secrets, []
        for chat_id, message_id, author_id, group in pending:
            try:
                await self.client.delete_message(chat_id, message_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("A message that looked like a key couldn't be deleted (%s)", type(exc).__name__)
            try:
                await self.client.send_message(author_id, SECRET_WARNING)
            except Exception:  # noqa: BLE001 - never pressed Start: say it where it was posted
                if group:
                    try:
                        await self.client.send_message(chat_id, "⚠️ A message that looked like a private key or recovery phrase was removed. "
                                                                "Never post one anywhere: Price Chat will never ask for it.")
                    except Exception:  # noqa: BLE001
                        pass
            logger.info("Deleted a message that looked like a key or recovery phrase (%s chat)", "a group" if group else "a private")

    async def _moderate(self) -> None:
        """The group rules: admins' /warn, /unmute, /strikes, and messages with links (app/telegram/moderation.py)."""
        from app.telegram import moderation

        if moderation.NO_MUTES and not TelegramIngestor._mutes_lifted:
            TelegramIngestor._mutes_lifted = True  # once per process: lift every mute the bot gave (owner, 2026-11-10)
            try:
                await moderation.lift_all_mutes(self.db, self.client)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Couldn't lift the group mutes (%s)", type(exc).__name__)
        pending, self._moderation = self._moderation, []
        if not pending:
            return
        state = get_bot_state(self.db)
        for item in pending:
            try:
                if item[0] == "delete":
                    await moderation.delete_quietly(self.client, item[1], item[2])
                    continue
                if item[0] == "cmd":
                    _, chat, uid, anon, cmd, words, r_uid, r_name, r_mid, mid = item
                    reply = await moderation.command(self.db, self.client, chat, uid, anon, cmd, words, r_uid, r_name, r_mid, mid, state.bot_id)
                else:
                    _, chat, uid, name, mid, text, *rest = item
                    held = rest[0] if rest else []
                    if held:  # a command in a rule-breaking message: it runs only if the message stays (its author is an admin)
                        try:
                            exempt = await moderation.is_admin(self.client, chat, uid)
                        except Exception:  # noqa: BLE001 - Telegram didn't answer: the message stays up (never act on a guess), so it's answered
                            exempt = True
                        if exempt:
                            for where, x in held:  # _moderate runs before _trading_os answers the commands of this batch
                                (pending if where == "mod" else self._commands).append(x)
                            continue
                    if item[0] == "word":
                        reply = await moderation.check_words(self.db, self.client, chat, uid, name, mid, text)
                    else:
                        reply = await moderation.check_links(self.db, self.client, chat, uid, name, mid, text, state.bot_username)
                if reply:
                    await self.client.send_message(chat, reply, html=True)
            except Exception as exc:  # noqa: BLE001 - one failed action never stops the others or the sync
                self.db.rollback()
                logger.warning("Group rule action not done (%s)", type(exc).__name__)

    async def _spamguard(self) -> None:
        """The GUMMY/BAKED groups' spam guard (app/telegram/spamguard.py). Never raises."""
        pending, self._spam = self._spam, []
        if not pending:
            return
        from app.config.settings import get_settings
        from app.telegram import spamguard

        try:
            res = await spamguard.run(self.db, self.client, get_settings(), pending)
            if res.get("deleted") or res.get("shadow"):
                logger.info("spam guard: %s", res)
        except Exception as exc:  # noqa: BLE001 - the guard never stops the sync
            self.db.rollback()
            logger.warning("spam guard not done (%s)", type(exc).__name__)

    async def _send_confirmations(self) -> None:
        """Ask "Sign in to Price Chat on <device>?" for each valid Start press just seen, with [Yes] / [No] buttons. Pressing
        Start alone never signs anyone in: a link someone else created must not take over (or link) an account by one tap."""
        pending, self._confirm = self._confirm, []
        for chat_id, q in pending:
            device = q.get("device") or "a browser"
            if q.get("purpose") == "link":
                text = (f"Connect this Telegram account to the Price Chat Passport “{q.get('passport') or '?'}” on Price Chat?\n\nRequested from: {device}\n\n"
                        "Only tap Yes if that is your own Passport and you started this yourself just now. "
                        "If someone sent you this link, tap No.")
                yes = "✅ Yes, connect it"
            else:
                text = (f"Sign in to Price Chat on {device}?\n\n"
                        "Only tap Yes if you started this sign-in yourself, on that device, just now. "
                        "If someone sent you this link, tap No: Yes would give them your account.")
                yes = "✅ Yes, sign me in"
            from app.members.auth import TELEGRAM_CONFIRM_PREFIX as P

            buttons = [[{"text": yes, "callback_data": f"{P}y:{q['request']}"}, {"text": "No", "callback_data": f"{P}n:{q['request']}"}]]
            try:
                await self.client.send_message(chat_id, text, buttons=buttons)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Sign-in question not sent (%s)", type(exc).__name__)

    async def _sign_in_answers(self, callbacks: list[dict]) -> None:
        """The [Yes] / [No] buttons under a sign-in question. Only the Telegram user who pressed Start can answer (once)."""
        from app.members.auth import TELEGRAM_CONFIRM_PREFIX, telegram_confirm

        done = {"login": "✅ Done! You're signed in to Price Chat.\n\nGo back to the Price Chat page in your browser: it continues by itself.",
                "link": "✅ Telegram is now connected to your Price Chat Passport.\n\nGo back to the Price Chat page in your browser."}
        for cq in callbacks:
            try:
                data = str(cq.get("data") or "")[len(TELEGRAM_CONFIRM_PREFIX):]
                uid = int((cq.get("from") or {}).get("id") or 0)
                answer, _, rid = data.partition(":")
                outcome, purpose = telegram_confirm(self.db, int(rid), uid, answer == "y") if uid and rid.isdigit() and answer in ("y", "n") else ("invalid", None)
                msg = cq.get("message") or {}
                if outcome == "invalid":
                    await self.client.answer_callback(cq.get("id", ""), "This sign-in request has expired or was already used. Start again on the website.", alert=True)
                    continue
                text = done.get(purpose or "login", done["login"]) if outcome == "verified" else "Cancelled. Nothing was signed in or connected."
                await self.client.answer_callback(cq.get("id", ""), "Done" if outcome == "verified" else "Cancelled")
                if msg.get("message_id") and (msg.get("chat") or {}).get("id"):
                    await self.client.edit_message_text(msg["chat"]["id"], msg["message_id"], text)  # the buttons go away
            except Exception as exc:  # noqa: BLE001 - best effort: the outcome is already saved
                self.db.rollback()
                logger.warning("Sign-in answer not handled (%s)", type(exc).__name__)

    def _answers_in(self, chat: object, sources: dict[int, TelegramSource]) -> bool:
        """A group the bot answers commands in: on the allow-list, or the signal group / VIP group set in Admin."""
        chat_id, username = getattr(chat, "chat_id", None), (getattr(chat, "username", None) or "").lower()
        if chat_id in sources or (username and username == self._signal_group()):
            return True
        try:
            from app.tradingbot.service import _is_group, settings as tb_settings

            gid = (tb_settings(self.db).telegram_group_id or "").strip()
            return bool(gid) and _is_group({"id": chat_id, "username": username}, gid)
        except Exception:  # noqa: BLE001 - unknown means no
            return False

    def _bakeds_group(self, chat: object, key: str = "baked_life") -> bool:
        """/baked is answered in BAKED's own group even though it isn't on the allow-list (nothing else there is read or stored);
        key="gummy_life": the same for GUMMY's own group, where his menu (/gummy, /league, /help, /rules) must answer too."""
        from app.models.exchange import ExSetting

        from app.config.settings import get_settings

        if get_settings().games_removed:  # owner 2026-12-29: the games are removed, their menus with them
            return False
        row = self.db.get(ExSetting, key)
        return row is not None and ((row.value or {}).get("msg") or {}).get("chat") == getattr(chat, "chat_id", None)

    def _signal_group(self) -> str:
        from app.tradingos.signals import settings as ts_settings

        if not hasattr(self, "_group_name"):
            try:
                self._group_name = (ts_settings(self.db).publish_chat or "").lstrip("@").lower()
            except Exception:  # noqa: BLE001
                self._group_name = ""
        return self._group_name

    async def _poll_answers(self, answers: list[dict]) -> None:
        """Predictions' native polls: each vote, change or retraction (app/predictions/polls.handle_answer). Never breaks the sync."""
        if not answers:
            return
        from app.config.settings import get_settings
        from app.predictions import polls

        settings = get_settings()
        from app.gummy_game import comedy

        for pa in answers:
            try:
                if comedy.mode(settings) != "off" and comedy.on_vote(self.db, pa):  # one of the comedy desk's polls
                    continue
                await polls.handle_answer(self.db, self.client, settings, pa)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Predictions poll answer not handled (%s)", type(exc).__name__)

    async def _predictions_pin_lines(self) -> None:
        """Delete Telegram's "pinned a message" line when the pin is our open daily Prediction (2026-11-29: pinned silently, no extra
        line in the chat). Only those lines; any other pin's line stays. Never breaks the sync."""
        pending, self._pin_lines = self._pin_lines, []
        if not pending:
            return
        from app.predictions import telegram as predictions

        try:
            ours = predictions.pinned_message_ids(self.db)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Predictions pin lines not checked (%s)", type(exc).__name__)
            return
        ours_by_id = {(c.lstrip("@").lower(), mid) for c, mid in ours} | {(c, mid) for c, mid in ours}
        for chat_id, line_id, username, pinned_id in pending:
            if (username.lower(), pinned_id) not in ours_by_id and (str(chat_id), pinned_id) not in ours_by_id:
                continue
            try:
                await self.client.delete_message(chat_id, line_id)
            except Exception as exc:  # noqa: BLE001 - e.g. no delete right: the line simply stays
                logger.info("Predictions pin line not deleted (%s)", type(exc).__name__)

    async def _captcha(self) -> None:
        """Group captcha (app/community/captcha.py): mute and ask the people who just joined; remove those whose time ran out."""
        from app.community import captcha

        from app.config.settings import get_settings

        joins, self._captcha_joins = self._captcha_joins, []
        settings = get_settings()
        if captcha.enabled(settings):
            try:
                if joins:
                    await captcha.on_joins(self.db, self.client, settings, joins)
                await captcha.expire(self.db, self.client)
            except Exception as exc:  # noqa: BLE001 - never breaks the sync
                self.db.rollback()
                logger.warning("Group captcha not handled (%s)", type(exc).__name__)
        try:  # the partners welcome (app/partners/welcome.py): on join while the captcha is off; batched; old welcomes deleted
            from app.partners import welcome

            if not captcha.enabled(settings):
                seen: set[tuple[int, int]] = set()
                for chat_id, user_id, name, _ in joins:
                    if (chat_id, user_id) not in seen:
                        seen.add((chat_id, user_id))
                        welcome.queue(self.db, chat_id, name)
            await welcome.flush(self.db, self.client)
        except Exception as exc:  # noqa: BLE001 - never breaks the sync
            self.db.rollback()
            logger.warning("Partners welcome not handled (%s)", type(exc).__name__)

    async def _captcha_answers(self, cbs: list[dict]) -> None:
        from app.community import captcha

        for cq in cbs:
            try:
                await captcha.handle_callback(self.db, self.client, cq)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Captcha button not handled (%s)", type(exc).__name__)

    async def _welcomes(self) -> None:
        """New people in the signal group: one short welcome with a Start button (the private setup comes after Start)."""
        from app.tradingos.bot import welcome_group

        pending, self._welcome = self._welcome, {}
        bot = get_bot_state(self.db).bot_username or "cryptopricechatbot"
        for chat_id, names in pending.items():
            try:
                text, buttons = welcome_group(names, bot)
                await self.client.send_message(chat_id, text, buttons, html=True)
            except Exception as exc:  # noqa: BLE001 - e.g. the bot may not post there: never breaks the sync
                logger.warning("Signal group welcome not sent (%s)", type(exc).__name__)

    async def _workers(self) -> None:
        """Worker System: record community joins (idempotent) and answer worker-link Starts privately. Never breaks the sync."""
        from app.workers import service as wk

        updates, self._wk_updates = self._wk_updates, []
        for u in updates:
            try:
                wk.joins_from_update(self.db, u)
                self.db.commit()
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Worker join not recorded (%s)", type(exc).__name__)
        from app.config.settings import get_settings

        if updates and get_settings().growth_center_mode == "on":  # Growth Center: every join and leave of the community, with its link
            from app.growth_center import service as gc

            for u in updates:
                try:
                    gc.record_update(self.db, u)
                    self.db.commit()
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Growth Center join not recorded (%s)", type(exc).__name__)
        starts, self._wk_starts = self._wk_starts, []
        for chat_id, user_id, code, username, is_bot in starts:
            try:
                await self.client.send_message(chat_id, wk.on_start(self.db, code, user_id, username, is_bot))
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Worker invite start not handled (%s)", type(exc).__name__)

    async def _link_owner(self) -> None:
        """Admin's "Link my Telegram": a valid code makes this private chat the owner-alerts chat, and the bot confirms in it (that
        message is the delivery proof: Admin shows the alerts as delivering only once Telegram accepted it)."""
        from app import alerts

        pending, self._owner_links = self._owner_links, []
        for chat_id, user_id, code in pending:
            try:
                ok = alerts.claim_owner_link(self.db, code, user_id)
                if ok:
                    await self.client.send_message(chat_id, "Price Chat: owner alerts are linked to this chat. Breaking news, rumours to review and "
                                                            "system problems will reach you here.")
                    row = alerts.settings_row(self.db)
                    row_state = self.db.get(alerts.OwnerAlert, "owner_link_ok") or alerts.OwnerAlert(key="owner_link_ok")
                    row_state.last_sent_at, row_state.sent_count, row_state.last_text = alerts.utcnow(), (row_state.sent_count or 0) + 1, f"confirmed to chat {row.telegram_chat}"
                    self.db.merge(row_state)
                    self.db.commit()
                    logger.info("owner alerts: linked to a private chat and confirmed by Telegram")
                else:
                    await self.client.send_message(chat_id, "That link has expired or was already used. Make a new one in Admin > Settings > Owner alerts.")
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Owner alert link not handled (%s)", type(exc).__name__)

    async def _gummy_reactions(self, reactions: list[dict]) -> None:
        """GUMMY Life: emoji reactions on the game message are taps (app/gummy_game/service.on_reaction). Never raises."""
        if not reactions:
            return
        from app.config.settings import get_settings
        from app.gummy_game import characters
        from app.gummy_game import service as gummy_life

        settings = get_settings()
        for r in reactions:
            for c in characters.ALL.values():  # whose game message was it? (each checks its own)
                try:
                    with characters.use(c):
                        if await gummy_life.on_reaction(self.db, self.client, settings, r):
                            break
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("%s reaction not handled (%s)", c.name, type(exc).__name__)

    async def _pulse_reaction_counts(self, counts: list[dict]) -> None:
        """Telegram Pulse (app/pulse/metrics): anonymous reaction totals on our announcement channel's posts, only while PULSE_OWN_METRICS
        is on. Never raises; the GUMMY game's message_reaction updates are a different type and never come here."""
        if not counts:
            return
        from app.config.settings import get_settings
        from app.pulse import modes

        if not modes.own_metrics(get_settings()):
            return
        from app.members.telegram_missions import channel_handle
        from app.pulse import metrics as pulse_metrics

        try:
            handle = channel_handle(self.db)
        except Exception:  # noqa: BLE001
            self.db.rollback()
            handle = None
        for c in counts:
            try:
                pulse_metrics.on_reaction_count(self.db, c, handle, utcnow())
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Pulse reaction count not stored (%s)", type(exc).__name__)

    async def _gummy_welcome(self) -> None:
        """GUMMY Welcome (app/members/gummy_welcome.py): the card for t.me/<bot>?start=gw, and the chance of an invite after a
        meaningful group message (every limit is checked there). Inert while GUMMY_WELCOME_MODE is off."""
        from app.config.settings import get_settings
        from app.members import gummy_welcome

        starts, self._gw_starts = self._gw_starts, []
        replies, self._comedy_replies = self._comedy_replies, []
        if replies:
            from app.gummy_game import comedy

            try:
                if comedy.mode() != "off":
                    for chat_id, user_id, reply_to in replies:
                        comedy.on_reply(self.db, chat_id, user_id, reply_to)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Comedy reply not counted (%s)", type(exc).__name__)
        msgs, self._gw_msgs = self._gw_msgs, []
        settings = get_settings()
        for item in starts:
            chat_id, user_id = item[0], item[1]
            try:
                if len(item) > 2 and item[2].startswith("ad_"):
                    from app.gummy_game import ads

                    await ads.start(self.db, self.client, settings, chat_id, user_id, item[2])
                    continue
                if len(item) > 2 and item[2] == "league":  # the GUMMY VS BAKED scoreboard
                    from app.gummy_game import league

                    await league.command(self.db, self.client, settings, chat_id, False)
                    continue
                if len(item) > 2:  # GUMMY's friendship: t.me/<bot>?start=ggfriend / ggforget
                    from app.gummy_game import characters, story

                    with characters.use("baked" if item[2].startswith("bk") else "gummy"):
                        if item[2].endswith("goals"):  # the player's own daily goals
                            from app.gummy_game import goals

                            await goals.open_panel(self.db, self.client, settings, chat_id, user_id)
                            continue
                        if item[2].endswith("menu"):
                            from app.gummy_game import menu

                            await menu.open_menu(self.db, self.client, settings, chat_id, user_id)
                            continue
                        await story.friend_start(self.db, self.client, chat_id, abs(user_id), forget=item[2].endswith("forget"))
                    continue
                await gummy_welcome.send_kiwi(self.db, self.client, settings, chat_id, user_id, "start")
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("GUMMY welcome card not sent (%s)", type(exc).__name__)
        if gummy_welcome.mode(settings) == "off":
            return
        for chat_id, user_id, message_id, text in msgs:
            await gummy_welcome.on_group_message(self.db, self.client, settings, chat_id, user_id, message_id, text)

    async def _crew_starts(self) -> None:
        """Invite your crew: record who invited this Telegram account and answer privately with the community link (only
        to the person who just pressed Start). A failure never affects the rest of the sync."""
        from app.members import crew

        pending, self._crew = self._crew, []
        for chat_id, user_id, code, is_bot in pending:
            try:
                text = await crew.on_start(self.db, self.client, code, user_id, is_bot)
                await self.client.send_message(chat_id, text)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Crew invite not handled (%s)", type(exc).__name__)

    async def _trading_os(self, callbacks: list[dict]) -> None:
        """Trading OS: answer the private-chat commands and signal-card buttons seen in this batch (after its commit)."""
        from app.tradingos import bot

        pending, self._commands = self._commands, []
        from app.config.settings import get_settings
        from app.predictions import telegram as predictions

        psettings = get_settings()
        from app.community import reconnect

        for chat_id, user_id, text, group, msg_id, chat_username, author in pending:
            from app.pulse import command as pulse_command

            if not group and pulse_command.is_ours(text):  # Telegram Pulse: the owner's /pulse (anyone else: the bot's usual answer)
                try:
                    if await pulse_command.handle(self.db, self.client, psettings, chat_id, user_id, text, group, utcnow()):
                        continue
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Pulse command not answered (%s)", type(exc).__name__)
                    continue
            from app.gummy_game import characters
            from app.gummy_game import service as gummy_life

            who = characters.BAKED if text.strip().split()[:1] and text.strip().split()[0].split("@")[0].lower() == "/baked" else characters.GUMMY
            with characters.use(who):
                ours = gummy_life.is_ours(text)
            if ours:  # GUMMY Life Support: /gummy, /baked (inert while that game's mode is off)
                try:
                    with characters.use(who):
                        answered = await gummy_life.handle_command(self.db, self.client, psettings, chat_id, user_id, group, msg_id)
                    if answered:
                        continue
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("GUMMY Life command not answered (%s)", type(exc).__name__)
                    continue
            from app.gummy_game import league

            from app.gummy_game import x_life

            if x_life.is_ours(text) and not group and x_life.mode(psettings) != "off":  # /tweet: a line for GUMMY's X, in the private chat
                try:
                    said = x_life.submit(self.db, psettings, user_id, author or "", text.strip()[len(text.strip().split()[0]):], utcnow().timestamp())
                    if said:
                        await self.client.send_message(chat_id, said)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("GUMMY's X line not taken (%s)", type(exc).__name__)
                continue
            if league.is_ours(text):  # the GUMMY VS BAKED League: /league (inert while LEAGUE_MODE is off)
                try:
                    if await league.command(self.db, self.client, psettings, chat_id, group, msg_id):
                        continue
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("League command not answered (%s)", type(exc).__name__)
                    continue
            from app.community import ai_consent

            if ai_consent.is_ours(text, psettings):  # Community AI consent: /aiconsent (COMMUNITY_AI_CONSENT=on), /aiwithdraw (always answered)
                try:
                    await ai_consent.handle_command(self.db, self.client, psettings, chat_id, user_id, text, group, msg_id, author)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("AI consent command not answered (%s)", type(exc).__name__)
                continue
            from app.vpn import tg as vpn_tg

            if vpn_tg.is_tester_command(text):  # /vpntester: the owner adds VPN testers (private chat only; anyone else gets nothing)
                try:
                    await vpn_tg.handle_tester_command(self.db, self.client, chat_id, user_id, text, group)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("VPN tester command not answered (%s)", type(exc).__name__)
                continue
            if reconnect.is_ours(text):  # Kiwi Reconnect: /reconnect_off, /reconnect_on (always answered: opting out never depends on a mode)
                try:
                    await reconnect.handle_command(self.db, self.client, chat_id, user_id, text, group, msg_id, author)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Reconnect command not answered (%s)", type(exc).__name__)
                continue
            try:  # Price Chat Predictions: /predict /rank /stats /leaderboard /remind (inert while PREDICTIONS_MODE is off)
                if predictions.mode(psettings) != "off" and predictions.is_ours(text):
                    if await predictions.handle_command(self.db, self.client, psettings, chat_id, user_id, text, group, msg_id, author):
                        continue
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Predictions command not answered (%s)", type(exc).__name__)
                continue
            try:
                await bot.handle_command(self.db, self.client, chat_id, user_id, text, group=group, reply_to=msg_id,
                                         chat_username=chat_username, author=author, throttle=True)  # heavy ones: per-user limit (TG-3)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                # TelegramError messages are written by our client and never carry the token (see client._call)
                logger.warning("Bot command not answered in chat %s (%s%s)", chat_id if group else "-", type(exc).__name__,
                               f": {str(exc)[:200]}" if isinstance(exc, TelegramError) else "")
                continue
            from app.members import gummy_welcome

            # after a command they sent: the only moment a GUMMY welcome invite may follow (strict limits; never raises)
            await gummy_welcome.after_command(self.db, self.client, psettings, chat_id, user_id, group, msg_id, text.split()[0].split("@")[0].lower())
        followups, self._followups = self._followups, []
        if followups:
            from app.tradingos import assist

            for chat_id, user_id, text, msg_id, replied_to in followups:
                try:
                    await assist.followup(self.db, self.client, chat_id, user_id, text, msg_id, replied_to)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Trade check follow-up not handled (%s)", type(exc).__name__)
        for cq in callbacks:
            from app.members import gummy_welcome

            from app.gummy_game import characters
            from app.gummy_game import service as gummy_life

            who = next((c for c in characters.ALL.values() if str(cq.get("data") or "").startswith(c.prefix)), None)
            if who is not None:  # GUMMY Life Support buttons (gg:), BAKED's (bk:)
                try:
                    with characters.use(who):
                        await gummy_life.handle_callback(self.db, self.client, psettings, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("GUMMY Life button not handled (%s)", type(exc).__name__)
                continue
            from app.gummy_game import ads

            if str(cq.get("data") or "").startswith(ads.PREFIX):  # the Telegram Ads onboarding
                try:
                    await ads.handle_callback(self.db, self.client, psettings, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Ads onboarding button not handled (%s: %s)", type(exc).__name__, str(exc)[:160])
                continue
            from app.gummy_game import league

            if str(cq.get("data") or "").startswith(league.PREFIX):  # the GUMMY VS BAKED League scoreboard
                try:
                    await league.handle_callback(self.db, self.client, psettings, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("League button not handled (%s)", type(exc).__name__)
                continue
            if str(cq.get("data") or "").startswith(gummy_welcome.CALLBACK):  # GUMMY Welcome: "Not interested"
                try:
                    await gummy_welcome.handle_callback(self.db, self.client, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("GUMMY welcome button not handled (%s)", type(exc).__name__)
                continue
            from app.community import ai_consent

            if str(cq.get("data") or "").startswith(ai_consent.PREFIX):  # Community AI consent: Allow / No thanks (only the asker)
                try:
                    await ai_consent.handle_callback(self.db, self.client, psettings, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("AI consent button not handled (%s)", type(exc).__name__)
                continue
            if str(cq.get("data") or "").startswith(reconnect.PREFIX):  # Kiwi Reconnect: "Don't tag me"
                try:
                    await reconnect.handle_callback(self.db, self.client, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Reconnect button not handled (%s)", type(exc).__name__)
                continue
            from app.vpn import tg as vpn_tg

            if str(cq.get("data") or "").startswith(vpn_tg.PREFIX):  # Kiwi VPN in the bot (VPN_TELEGRAM_MODE)
                try:
                    await vpn_tg.handle_callback(self.db, self.client, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Vortex VPN button not handled (%s)", type(exc).__name__)
                continue
            from app.kiwi import tg as kiwi_tg

            if str(cq.get("data") or "").startswith(kiwi_tg.PREFIX):  # Kiwi Services menu (KIWI_SERVICES_MODE)
                try:
                    await kiwi_tg.handle_callback(self.db, self.client, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Vortex AI Services button not handled (%s)", type(exc).__name__)
                continue
            if str(cq.get("data") or "").startswith(predictions.PREFIX):  # Price Chat Predictions buttons
                try:
                    await predictions.handle_callback(self.db, self.client, psettings, cq)
                except Exception as exc:  # noqa: BLE001
                    self.db.rollback()
                    logger.warning("Predictions button not handled (%s: %s)", type(exc).__name__, str(exc)[:200])
                continue
            try:
                if str(cq.get("data") or "").startswith(("fc:", bot.CHART_PREFIX)) and await bot.fc_button_throttled(self.client, cq):
                    continue
                if await bot.trade_button_throttled(self.client, cq):  # trading buttons: per-user limit
                    continue
                await bot.handle_callback(self.db, self.client, cq)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Signal button not handled (%s: %s)", type(exc).__name__, str(exc)[:200])

    async def _private_group(self, updates: list[dict]) -> None:
        """Join requests / joins / leaves for the VIP Trading Bot private group (after the batch is committed, so a
        failure here never loses messages). Updates for any other chat are ignored."""
        from app.tradingbot.service import on_update

        if any("chat_member" in u for u in updates):  # Kiwi Reconnect: who left, was removed or became an admin in the community group
            try:
                from app.community import reconnect

                _, ids = reconnect.community_ids(self.db)
                for u in updates:
                    if "chat_member" in u:
                        reconnect.on_member_update(self.db, u, ids, utcnow())
                self.db.commit()
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Reconnect membership update not stored (%s)", type(exc).__name__)
        for update in updates:
            try:
                await on_update(self.db, self.client, update)
            except Exception as exc:  # noqa: BLE001
                self.db.rollback()
                logger.warning("Private group update not handled (%s)", type(exc).__name__)

    def _store(self, source: TelegramSource, msg: ParsedMessage, report: SyncReport) -> None:
        store_message(self.db, source, msg, report)


def store_message(db: Session, source: TelegramSource, msg: ParsedMessage, report: SyncReport) -> None:
    """Store one message from an authorised source (bot or account mode). Duplicates are skipped;
    an edited message updates the stored text and is processed again."""
    existing = db.scalar(
        select(TelegramMessage).where(
            TelegramMessage.chat_id == msg.chat.chat_id, TelegramMessage.message_id == msg.message_id
        )
    )
    if existing is not None:
        if msg.edited and msg.text != existing.text:
            existing.text = msg.text
            existing.edited_at = msg.edited_at or utcnow()
            existing.processed_at = None  # re-process the new wording
            report.edited += 1
        else:
            report.duplicates += 1
        return

    db.add(
        TelegramMessage(
            source_id=source.id,
            chat_id=msg.chat.chat_id,
            message_id=msg.message_id,
            thread_id=msg.thread_id,
            reply_to_message_id=msg.reply_to_message_id,
            author_id=msg.author_id,
            author_name=msg.author_name,
            author_is_bot=msg.author_is_bot,
            sent_at=msg.sent_at,
            edited_at=msg.edited_at,
            text=msg.text,
            media_type=msg.media_type,
            forward_from=msg.forward_from,
            forward_date=msg.forward_date,
        )
    )
    db.flush()  # surfaces a duplicate in the same batch immediately
    source.message_count += 1
    if source.last_message_at is None or msg.sent_at > source.last_message_at:
        source.last_message_at = msg.sent_at
    report.stored += 1
    report.sources.add(source.id)


def new_members_in_signal_group(update: object, group_username: str) -> tuple[int, list[str]] | None:
    """(chat id, first names) of people (not bots) who just joined the Trading OS signal group, from Telegram's join message."""
    if not group_username or not isinstance(update, dict):
        return None
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if (chat.get("username") or "").lower() != group_username:
        return None
    names = [str(u.get("first_name") or u.get("username") or "there")[:40] for u in msg.get("new_chat_members") or [] if not u.get("is_bot")]
    return (int(chat["id"]), names) if names else None
