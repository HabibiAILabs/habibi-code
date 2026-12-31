"""Resolve test dependencies from this checkout, regardless of its directory name."""
import os
from pathlib import Path
import shutil
import termios

habibi = Path(__file__).resolve().parent / "habibi"
rust = Path(os.environ["HABIBI_RUST_BIN"]).resolve() if os.environ.get("HABIBI_RUST_BIN") else None
clients = [habibi, rust] if rust else [habibi]
replay_pairs = [(rust, habibi), (habibi, rust)] if rust else [(habibi, habibi)]
magick = shutil.which("magick") or "convert"


def terminal_state(slave):
    # Some Darwin PTY defaults are normalized by the very first tcsetattr.
    # Establish a reproducible baseline using the same kernel round trip.
    termios.tcsetattr(slave, termios.TCSANOW, termios.tcgetattr(slave))
    return termios.tcgetattr(slave)


def assert_restored(slave, initial):
    after = termios.tcgetattr(slave)
    assert after == initial, (initial, after)


def assert_exited(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return
    raise AssertionError(f"Child process {pid} still exists")
