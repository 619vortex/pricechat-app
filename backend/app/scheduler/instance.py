"""Which process may run background jobs (ops hygiene, 2026-12-17).

The incident: two stray Railway projects, both named "backend" (b894e0b2 created 11-10, 2d8d241f created 11-19), came from a bare
CLI upload in a worktree that wasn't linked to the production project. Each ran a full copy of the backend with the WHOLE scheduler
for weeks: no tokens, no volume, a throwaway SQLite, polling the same news outlets every 5 minutes from Railway's IPs (~$21.5 a month).
Both were deleted on 2026-12-17. This module makes the next one harmless: such a copy keeps its web app up and runs NO jobs.

Decision, in order (`decide`):

0. STANDBY_REPLICA=true (the DGX Spark migration's stage S1, 2026-12-18): refused, role "standby", whatever else is set. A standby is
   the API on a restored copy of the database; it must never act (app/standby.py also refuses its outbound requests).
1. SCHEDULER_NODE_ROLE set explicitly: it needs SCHEDULER_NODE_TOKEN whose sha256 is in SCHEDULER_NODE_TOKEN_SHA256 (comma list), else
   refused. Roles:
     - "platform": the Railway API server's job set (what production runs today).
     - "intel":    the DGX Spark's data-collection node (migration stage S3, 2026-12-18). It runs ONLY the jobs in
                   `ROLE_JOBS["intel"]`: store-only collectors that never publish. Everything else is off on that node, and
                   app/standby.py refuses its publishing requests (Telegram, X, ...: Railway stays the single publisher). The same DB
                   lease below keeps one holder per role. The Spark pulls work over the outbound worker protocol; it never opens a port.
2. On Railway (any RAILWAY_PROJECT_ID / RAILWAY_SERVICE_ID / RAILWAY_ENVIRONMENT_ID): runs only when (project, service, environment)
   is in AUTHORISED_RAILWAY (production's ids, in code) or in SCHEDULER_RAILWAY_ALLOW ("project:service:environment", comma list).
   So production needs NO new variable: Railway sets its ids itself.
3. Anywhere else (the owner's PC, tests, a laptop with its own SQLite): role "local", today's behaviour unchanged.

A refused process logs ONE error line at start, serves the API, and runs nothing: no schedule, no own-lane loop, no manual run, no
watchdog, not even the job-row sync. Separately, `app/scheduler/lease.py` keeps ONE running scheduler per database (a doubled replica
waits as a standby).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

# Production: project "pricechat", service "api", environment "production" (the same ids as scripts/railway_api.py).
PRODUCTION_PROJECT = "c2a48c3b-60de-4eec-80a3-1e7cf5ff3e26"
PRODUCTION_SERVICE = "31aa4104-6d97-471f-b6cf-d7ab27633767"
PRODUCTION_ENVIRONMENT = "7c06bad6-768e-4625-9a69-7251e6225a89"
AUTHORISED_RAILWAY: dict[tuple[str, str, str], str] = {
    (PRODUCTION_PROJECT, PRODUCTION_SERVICE, PRODUCTION_ENVIRONMENT): "platform",
}

# role -> implemented? A role that isn't implemented runs no jobs.
ROLES: dict[str, bool] = {"platform": True, "local": True, "intel": True}
# Roles that run ONLY an allow-listed job set. "intel": store-only market collectors that read public data and never publish
# (each one's body is a single `record`/`collect` call into its own tables; app/jobs.py). Adding a job here is a review decision:
# it must not send, post or trade (app/standby.py refuses those for this role anyway).
ROLE_JOBS: dict[str, frozenset[str]] = {
    "intel": frozenset({"tradingos.oi", "tradingos.structure", "growth.collect"}),
}
RAILWAY_KEYS = ("RAILWAY_PROJECT_ID", "RAILWAY_SERVICE_ID", "RAILWAY_ENVIRONMENT_ID")


@dataclass(frozen=True, slots=True)
class InstanceDecision:
    authorised: bool
    role: str | None  # platform | local | intel | None (refused before a role was known)
    reason: str  # one plain sentence, ids only (never a token)
    on_railway: bool
    project: str = ""
    service: str = ""
    environment: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _short(v: str) -> str:
    return v[:8] if v else "unset"


def _allow_list(raw: str) -> set[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    for item in raw.replace(";", ",").split(","):
        parts = [p.strip() for p in item.split(":")]
        if len(parts) == 3 and all(parts):
            out.add((parts[0], parts[1], parts[2]))
    return out


def _token_ok(token: str, hashes: str) -> bool:
    if not token:
        return False
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return digest in {h.strip().lower() for h in hashes.replace(";", ",").split(",") if h.strip()}


def decide(settings: Any, env: Mapping[str, str] | None = None) -> InstanceDecision:
    """May this process run background jobs, and in which role? Pure: reads `settings` and `env` (default os.environ)."""
    env = os.environ if env is None else env
    project, service, environment = (env.get(k, "").strip() for k in RAILWAY_KEYS)
    on_railway = bool(project or service or environment)
    ids = {"project": project, "service": service, "environment": environment}
    where = f"project {_short(project)}, service {_short(service)}, environment {_short(environment)}"

    if bool(getattr(settings, "standby_replica", False)):
        return InstanceDecision(False, "standby", "STANDBY_REPLICA=true: a standby replica on a restored copy of the database runs no "
                                "background job and publishes nothing", on_railway, **ids)

    role = (getattr(settings, "scheduler_node_role", "") or "").strip().lower()
    if role:
        secret = getattr(settings, "scheduler_node_token", None)
        token = secret.get_secret_value().strip() if secret is not None else ""
        if not _token_ok(token, getattr(settings, "scheduler_node_token_sha256", "") or ""):
            return InstanceDecision(False, role, f"SCHEDULER_NODE_ROLE={role} is set but SCHEDULER_NODE_TOKEN doesn't match "
                                    "SCHEDULER_NODE_TOKEN_SHA256", on_railway, **ids)
        if role not in ROLES:
            return InstanceDecision(False, role, f"unknown SCHEDULER_NODE_ROLE {role!r} (known: {', '.join(sorted(ROLES))})", on_railway, **ids)
        if not ROLES[role]:
            return InstanceDecision(False, role, f"role {role!r} is reserved (the Spark compute node) and not implemented yet", on_railway, **ids)
        return InstanceDecision(True, role, f"authorised by SCHEDULER_NODE_ROLE={role} and its token", on_railway, **ids)

    if on_railway:
        key = (project, service, environment)
        allowed = dict(AUTHORISED_RAILWAY)
        for extra in _allow_list(getattr(settings, "scheduler_railway_allow", "") or ""):
            allowed.setdefault(extra, "platform")
        if key in allowed:
            return InstanceDecision(True, allowed[key], f"authorised Railway service ({where})", True, **ids)
        return InstanceDecision(False, None, f"this Railway service is not authorised to run background jobs ({where}). Only "
                                "production's pricechat/api is. A stray copy from a bare `railway up`? Delete it in the Railway "
                                "dashboard; to authorise a new service on purpose, add it to AUTHORISED_RAILWAY or "
                                "SCHEDULER_RAILWAY_ALLOW", True, **ids)

    return InstanceDecision(True, "local", "not on Railway: local machine (today's behaviour)", False, **ids)


def jobs_off_for_role(decision: InstanceDecision, names: Iterable[str]) -> set[str]:
    """The jobs a role-restricted process must not run (everything outside ROLE_JOBS[role]); empty for the other roles."""
    allowed = ROLE_JOBS.get(decision.role or "")
    if allowed is None:
        return set()
    return {n for n in names if n not in allowed}
