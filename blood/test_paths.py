"""Resolve test dependencies from this checkout, regardless of its directory name."""
import os
from pathlib import Path
import shutil

repo = Path(__file__).resolve().parents[1]
rust = Path(os.environ.get("HABIBI_RUST_BIN", repo / "target/release/habibi")).resolve()
magick = shutil.which("magick") or "convert"
