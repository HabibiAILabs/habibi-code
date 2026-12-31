"""Run the offline integration suite. Build habibi-blood first."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from test_paths import rust

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--no-browser", action="store_true", help="omit the Chromium screenshot suite on systems without Chrome or Chromium")
args = parser.parse_args()
if not rust.is_file():
    sys.exit(f"Missing Rust reference binary at {rust}. Run cargo build --locked --release -p habibi or set HABIBI_RUST_BIN.")
tests = ["smoke.py", "compare.py", "interop.py", *sorted(p.name for p in root.glob("*_test.py"))]
if args.no_browser:
    tests.remove("rich_test.py")
    print("Skipping rich_test.py (--no-browser)")


def run(test):
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, HABIBI_RUST_BIN=str(rust), XDG_CONFIG_HOME=home + "/config",
                   XDG_DATA_HOME=home + "/data", XDG_CACHE_HOME=home + "/cache",
                   PATH="/usr/bin:/bin:" + os.environ["PATH"], HABIBI_NO_UPDATE_CHECK="1")
        for name in ("OLLAMA_HOST", "OSC7577_TOKEN", "TMUX", "TMUX_PANE"):
            env.pop(name, None)
        try:
            result = subprocess.run([sys.executable, test], cwd=root, env=env, timeout=45,
                                    capture_output=True, text=True)
        except subprocess.TimeoutExpired:
            return f"{test}: timed out"
        if result.returncode:
            return f"{test} failed\n{result.stdout}\n{result.stderr}"
        print(test, "passed", flush=True)


with ThreadPoolExecutor(max_workers=4) as pool:
    failures = [error for error in pool.map(run, tests) if error]
if failures:
    sys.exit("\n".join(failures))
print(f"All {len(tests)} integration suites passed")
