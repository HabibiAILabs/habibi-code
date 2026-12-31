"""Resolve test dependencies from this checkout, regardless of its directory name."""
import os
from pathlib import Path
import shutil
import sys
import termios

habibi = Path(__file__).resolve().parent / "habibi"
rust = Path(os.environ["HABIBI_RUST_BIN"]).resolve() if os.environ.get("HABIBI_RUST_BIN") else None
clients = [habibi, rust] if rust else [habibi]
replay_pairs = [(rust, habibi), (habibi, rust)] if rust else [(habibi, habibi)]
magick = shutil.which("magick") or "convert"


def terminal_state(slave):
    state = termios.tcgetattr(slave)
    if sys.platform == "darwin":
        # XNU tty.c sets PENDIN when restoring ICANON until the next input.
        # This is transient kernel state. Compare all user-configurable bits.
        state[3] &= ~termios.PENDIN
    return state


def assert_restored(slave, initial):
    after = terminal_state(slave)
    assert after == initial, (initial, after)


def assert_exited(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"Child process {pid} still exists")
