"""One running scheduler per database (ops hygiene, 2026-12-17).

A row in `scheduler_leases` names the holder and an expiry. The running scheduler renews it every RENEW_S; a second scheduler on the
same database (a doubled Railway replica, a second backend pointed at the same file) finds a live lease held by someone else, logs one
warning and stays a STANDBY: its loop keeps checking, runs no job, and takes over by itself once the holder's lease has lapsed (TTL_S
after the holder died). A graceful stop releases the lease, so a normal restart or deploy resumes at once; after a crash the next
process waits at most TTL_S.

Acquire / renew is one conditional UPDATE (holder = me OR expired), then an INSERT for the very first row; both are atomic on SQLite
and Postgres, so two processes can never both believe they hold it.
"""

from __future__ import annotations

import logging
import os
import socket
import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import utcnow
from app.models.routing import SchedulerLease

logger = logging.getLogger(__name__)

TTL_S, RENEW_S = 60.0, 15.0


def holder_id() -> str:
    """Unique per process: host, pid, Railway deployment/replica (when set) and a random suffix. No secrets."""
    parts = [socket.gethostname()[:40], str(os.getpid())]
    for k in ("RAILWAY_DEPLOYMENT_ID", "RAILWAY_REPLICA_ID"):
        v = os.environ.get(k, "").strip()
        if v:
            parts.append(v[:8])
    parts.append(uuid.uuid4().hex[:8])
    return ":".join(parts)[:128]


class SchedulerLeaseHolder:
    def __init__(self, session_factory: sessionmaker[Session], name: str = "platform", holder: str | None = None,
                 ttl_s: float = TTL_S, renew_s: float = RENEW_S) -> None:
        self.session_factory = session_factory
        self.name = name
        self.holder = holder or holder_id()
        self.ttl_s, self.renew_s = ttl_s, renew_s
        self.held = False
        self.last_ok_at: datetime | None = None  # when we last acquired / renewed
        self.other: str | None = None  # the other holder while we are a standby
        self.other_expires_at: datetime | None = None
        self._warned = False

    def hold(self, now: datetime | None = None) -> bool:
        """Acquire or renew (at most every renew_s). True while this process holds the lease. Never raises."""
        now = now or utcnow()
        if self.held and self.last_ok_at is not None and (now - self.last_ok_at).total_seconds() < self.renew_s:
            return True
        try:
            got = self._try(now)
        except SQLAlchemyError:
            # can't reach the table: keep running only while our last renewal is still inside the TTL (never two holders)
            logger.warning("Scheduler lease: database error", exc_info=True)
            got = self.held and self.last_ok_at is not None and (now - self.last_ok_at).total_seconds() < self.ttl_s
            self.held = got
            return got
        if got:
            if not self.held:
                logger.info("Scheduler lease %r acquired by %s", self.name, self.holder)
            self.held, self.last_ok_at, self.other, self.other_expires_at, self._warned = True, now, None, None, False
        else:
            if self.held:
                logger.error("Scheduler lease %r LOST to %s: this scheduler stops running jobs", self.name, self.other)
            elif not self._warned:
                logger.warning("Scheduler lease %r is held by %s (until %s): this scheduler stays a standby and runs no jobs",
                               self.name, self.other, self.other_expires_at)
                self._warned = True
            self.held = False
        return self.held

    def _try(self, now: datetime) -> bool:
        exp = now + timedelta(seconds=self.ttl_s)
        with self.session_factory() as db:
            res = db.execute(
                update(SchedulerLease)
                .where(SchedulerLease.name == self.name,
                       or_(SchedulerLease.holder == self.holder, SchedulerLease.expires_at < now))
                .values(holder=self.holder, renewed_at=now, expires_at=exp)
                .execution_options(synchronize_session=False)
            )
            if res.rowcount:
                row = db.get(SchedulerLease, self.name)
                if row is not None and row.holder == self.holder and row.acquired_at is not None and not self.held:
                    row.acquired_at = now
                db.commit()
                return True
            row = db.get(SchedulerLease, self.name)
            if row is None:
                db.add(SchedulerLease(name=self.name, holder=self.holder, acquired_at=now, renewed_at=now, expires_at=exp))
                try:
                    db.commit()
                    return True
                except IntegrityError:  # someone else inserted it first
                    db.rollback()
                    row = db.get(SchedulerLease, self.name)
            db.rollback()
            self.other = row.holder if row is not None else None
            self.other_expires_at = row.expires_at if row is not None else None
            return False

    def release(self) -> None:
        """Expire our lease now (graceful stop), so the next process starts without waiting out the TTL."""
        if not self.held:
            return
        try:
            with self.session_factory() as db:
                now = utcnow()
                db.execute(update(SchedulerLease).where(SchedulerLease.name == self.name, SchedulerLease.holder == self.holder)
                           .values(expires_at=now - timedelta(seconds=1), renewed_at=now).execution_options(synchronize_session=False))
                db.commit()
        except SQLAlchemyError:
            logger.warning("Scheduler lease: release failed (the next scheduler waits out the TTL)", exc_info=True)
        self.held = False

    def status(self) -> dict[str, Any]:
        return {"name": self.name, "holder": self.holder, "held": self.held,
                "last_renewed_at": self.last_ok_at.isoformat() if self.last_ok_at else None,
                "other_holder": self.other, "other_expires_at": self.other_expires_at.isoformat() if self.other_expires_at else None,
                "ttl_s": self.ttl_s}
