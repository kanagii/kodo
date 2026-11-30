# apps/tracer/sandbox.py
"""
Runs the trace engine in a separate Python process (sandbox_runner.py).

Why: the engine runs student code with exec(). check_source() blocks the known
escapes, but if one is ever missed, the child process has:
  - no environment variables, so no DB password, SECRET_KEY or Supabase key
    (the web process keeps those; the child never gets a copy, and on Linux
    can't read them from /proc either, see _hide_own_environment),
  - memory/CPU/file/process limits (Linux),
  - a hard kill timeout, which also stops C-level hangs the engine's own
    3-second check can't interrupt (e.g. 10 ** (10 ** 8)).
At most MAX_CONCURRENT children run per web process, so a burst of traces
can't exhaust the server's memory.
"""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

RUNNER = Path(__file__).resolve().with_name("sandbox_runner.py")
HARD_TIMEOUT = 8  # seconds, for the whole child: start-up + trace + JSON
MAX_CONCURRENT = 2
QUEUE_WAIT = 15  # seconds to wait for a free slot before giving up

_slots = threading.BoundedSemaphore(MAX_CONCURRENT)


def _hide_own_environment():
    """Linux: mark this web process non-dumpable, so a child running as the
    same user can't read our environment from /proc/<pid>/environ (or ptrace
    us) even if it escaped the engine's checks. Does nothing elsewhere."""
    if not sys.platform.startswith("linux"):
        return
    try:
        import ctypes
        PR_SET_DUMPABLE = 4
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
    except (OSError, AttributeError):
        pass


_hide_own_environment()


def _child_env():
    """Empty environment. Windows can't start Python without SYSTEMROOT."""
    env = {}
    if os.name == "nt" and "SYSTEMROOT" in os.environ:
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return env


def run_isolated(source_code, data_structure="", driver=None):
    """Same contract as engine.run_traced_code: returns (steps, error_message)."""
    if not _slots.acquire(timeout=QUEUE_WAIT):
        return [], "Kodo is busy running other traces. Try again in a moment."
    try:
        request = json.dumps({
            "source": source_code, "data_structure": data_structure, "driver": driver,
        })
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(RUNNER)],
                input=request, capture_output=True, text=True, encoding="utf-8",
                env=_child_env(), cwd=str(RUNNER.parent), timeout=HARD_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return [], f"Stopped after {HARD_TIMEOUT}s — the code took too long."
        except OSError:
            return [], "The tracer couldn't start. Please try again."
        if proc.returncode != 0:
            # killed by a limit (memory, CPU) or crashed; stderr is never shown
            return [], "Stopped: the code used too much memory or time."
        try:
            result = json.loads(proc.stdout)
            return result["steps"], result["error"]
        except (ValueError, KeyError, TypeError):
            return [], "The tracer returned an unreadable result."
    finally:
        _slots.release()
