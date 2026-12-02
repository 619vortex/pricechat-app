"""Keeps the local Ollama answering (owner, 2026-12-02: "Add automatic recovery when the local model becomes unavailable"). Used by the intel
worker (pricechat_worker/intel.py), checked at every heartbeat:

- nothing listens on Ollama's port for DOWN_S (the tray app gets that long to start it by itself): start `ollama serve`;
- it listens but /api/tags doesn't answer for DOWN_S, or HANG_TIMEOUTS chat/embed calls in a row time out: end the process listening on the
  port (only if it is ollama.exe, with its llama-server children) and start it again.

One action per COOLDOWN_S (doubling to MAX_COOLDOWN_S while it doesn't help), so a broken install or a busy GPU never becomes a restart loop.
Other programs on this PC use the same Ollama: a restart interrupts their request too, which is why a hang needs proof. Only a loopback
OLLAMA_URL is managed. Windows only; elsewhere it does nothing."""

from __future__ import annotations

import logging
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

log = logging.getLogger("intel")
DOWN_S = 60.0
HANG_TIMEOUTS = 3
HANG_S = 180.0  # ... spread over at least this long
COOLDOWN_S = 300.0
MAX_COOLDOWN_S = 3600.0
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _exe() -> Path | None:
    p = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "Programs" / "Ollama" / "ollama.exe"
    return p if p.exists() else None


def _user_env(name: str) -> str:
    """A user environment variable, also when the task started before the user's environment was loaded."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            return str(winreg.QueryValueEx(k, name)[0])
    except (ImportError, OSError):
        return ""


class Guard:
    def __init__(self, url: str, clock: Callable[[], float] = time.monotonic) -> None:
        u = urlparse(url)
        self.host, self.port = u.hostname or "", u.port or 11434
        self.clock = clock
        self.down_since: float | None = None
        self.timeouts: list[float] = []
        self.next_action = 0.0
        self.cooldown = COOLDOWN_S
        self.actions = 0
        self.enabled = sys.platform == "win32" and self.host in ("127.0.0.1", "localhost", "::1") and (os.environ.get("INTEL_OLLAMA_GUARD", "on") != "off")

    # what the worker reports
    def ok(self) -> None:
        """A chat or an embedding answered: the model works."""
        self.timeouts = []
        self.cooldown = COOLDOWN_S

    def timed_out(self) -> None:
        self.timeouts.append(self.clock())

    def check(self, tags_ok: bool) -> str:
        """Called at each heartbeat. Returns what it did: "" | "started" | "restarted" | "failed"."""
        if not self.enabled:
            return ""
        now = self.clock()
        if tags_ok:
            self.down_since = None
            hung = len(self.timeouts) >= HANG_TIMEOUTS and self.timeouts[-1] - self.timeouts[0] >= HANG_S
            if not hung:
                return ""
            why = f"{len(self.timeouts)} model calls in a row timed out"
        else:
            if self.down_since is None:
                self.down_since = now
            if now - self.down_since < DOWN_S:
                return ""
            why = f"not answering for {now - self.down_since:.0f}s"
        if now < self.next_action:
            return ""
        self.next_action = now + self.cooldown
        self.cooldown = min(self.cooldown * 2, MAX_COOLDOWN_S)
        self.timeouts = []
        self.actions += 1
        listening = self.listening()
        log.warning("ollama: %s; %s", why, "restarting it" if listening else "starting it")
        if listening and not self.stop():
            return "failed"
        return ("restarted" if listening else "started") if self.start() else "failed"

    # the system side (tests replace these)
    def listening(self) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=2):
                return True
        except OSError:
            return False

    def _listener_pid(self) -> int | None:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout
        m = re.search(rf"^\s*TCP\s+(?:127\.0\.0\.1|0\.0\.0\.0):{self.port}\s+\S+\s+LISTENING\s+(\d+)", out, re.M)
        return int(m.group(1)) if m else None

    def stop(self) -> bool:
        try:
            pid = self._listener_pid()
            if pid is None:
                return True
            name = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=20,
                                  creationflags=NO_WINDOW).stdout
            if not name.lower().startswith('"ollama.exe"'):
                log.warning("ollama: port %s is held by something else; left alone", self.port)
                return False
            r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
            time.sleep(3.0)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError) as e:
            log.warning("ollama: couldn't stop it (%s)", type(e).__name__)
            return False

    def start(self) -> bool:
        if self.listening():  # the tray app brought it back by itself
            return True
        exe = _exe()
        if exe is None:
            log.warning("ollama: ollama.exe not found")
            return False
        env = dict(os.environ)
        if models := _user_env("OLLAMA_MODELS"):
            env["OLLAMA_MODELS"] = models
        detached = NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        for flags in (detached | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0), detached):  # its life isn't the task's
            try:
                subprocess.Popen([str(exe), "serve"], env=env, creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True)
                return True
            except OSError as e:
                log.info("ollama: start attempt failed (%s)", e)
        return False
