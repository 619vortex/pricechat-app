"""Community Radar on the owner's PC AI worker (owner, 2026-11-30: "connect Community Radar to our existing PC AI worker, with lower priority
than the Terminal Editor"). Production has no local model (Ollama at 127.0.0.1 doesn't exist on Railway), so community embeddings go over the
intel channel the PC already serves (kind intel.embed, the same nomic-embed-text the editor's memory uses).

How it works without blocking anything:
- embed(texts) answers from finished intel.embed jobs (key "cm:<hash>"). Texts with no answer yet are queued as bulk jobs and the call raises
  PcEmbeddingsPending, so community.process leaves the batch unprocessed and tries again on its next run (nothing is skipped or lost).
- The channel's claim order puts "cm:" jobs after every other job (app/intel/channel.claim), so the AI editor's decisions and its own
  embeddings always go first; its evaluation is untouched.
- Nothing is queued while the PC is offline; at most MAX_QUEUE texts per call.
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.providers.base import EmbeddingProvider, EmbeddingPurpose
from app.providers.errors import ProviderError

MAX_QUEUE = 200
KEY_PREFIX = "cm:"


class PcEmbeddingsPending(ProviderError):
    """Embeddings are queued on the PC worker; try the batch again later."""

    code = "pc_embeddings_pending"


def key_of(text: str, purpose: str) -> str:
    return KEY_PREFIX + hashlib.sha256(f"{purpose}\n{text}".encode()).hexdigest()[:40]


class PcQueueEmbedder(EmbeddingProvider):
    name = "pc-worker"

    def __init__(self, db: Session, settings: Any, model: str | None = None) -> None:
        dim = int(getattr(settings, "intel_embed_dim", 768) or 768)
        super().__init__(model or f"pc-nomic-{dim}")
        self.db, self.settings = db, settings

    async def embed(self, texts: list[str], purpose: EmbeddingPurpose = "document") -> list[list[float]]:
        from app.intel import channel, router
        from app.models.intel import IntelJob

        keys = [key_of(t[:2000], purpose) for t in texts]
        jobs: dict[str, IntelJob] = {}
        for i in range(0, len(keys), 500):
            for j in self.db.scalars(select(IntelJob).where(IntelJob.kind == "intel.embed", IntelJob.key.in_(keys[i:i + 500]))
                                     .order_by(IntelJob.id)):
                jobs[j.key or ""] = j  # the newest per key wins
        vectors: list[list[float] | None] = []
        missing: list[tuple[str, str]] = []
        for t, k in zip(texts, keys):
            j = jobs.get(k)
            out = (j.result or {}).get("output") if j is not None and j.status == "done" and j.result_by == "pc" else None
            if isinstance(out, list) and out:
                vectors.append([float(x) for x in out])
                continue
            vectors.append(None)
            if j is None or j.status in ("failed", "expired"):
                missing.append((t[:2000], k))
        if all(v is not None for v in vectors):
            return [v for v in vectors if v is not None]
        queued = 0
        online = channel.pc_online(self.db, utcnow(), self.settings)
        if missing and online:
            for t, k in missing[:MAX_QUEUE]:
                if router.enqueue(self.db, "intel.embed", {"text": t, "purpose": purpose}, "bulk", key=k, settings=self.settings) is None:
                    break
                queued += 1
        waiting = sum(1 for v in vectors if v is None)
        raise PcEmbeddingsPending(f"{waiting} community embeddings waiting for the PC worker ({queued} queued now)"
                                  + ("" if online else "; the PC is offline"))
