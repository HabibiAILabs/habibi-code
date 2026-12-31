"""Session browser, safe switching, stored defaults and failed-open recovery."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile

from test_paths import habibi as exe
with tempfile.TemporaryDirectory() as home:
    root = Path(home)
    env = dict(PATH="/usr/bin:/bin", HOME=home)

    def run(*args, lines="", cwd=root):
        p = subprocess.run([exe, *args], cwd=cwd, env=env, input=lines + "/quit\n",
                           capture_output=True, check=True, text=True, timeout=5)
        return p.stdout

    legacy = root / ".config/habibi/settings.json"
    legacy.parent.mkdir(parents=True)
    previous = dict(provider="claude", models={"ollama": "custom", "claude": "original"},
                    preferences={"status_ram": False, "yolo": True}, ollama_url=None)
    legacy.write_text(json.dumps(previous))
    legacy.chmod(0o600)
    defaults = root / ".config/habibi-blood/settings.json"
    before = run("--ephemeral", lines="/status\n/settings\n")
    assert "claude · original" in before and "RAM false" in before and not defaults.exists(), before
    previous["ollama_url"] = "http://127.0.0.1:17777"
    legacy.write_text(json.dumps(previous))
    target = root / "other.jsonl"
    run("--session", target, "--provider", "claude",
        lines="/model saved\n/settings turns 7\n/settings sticky off\n/settings codemode off\n")
    with target.open("a") as file:
        print(json.dumps(dict(record="message", message=dict(type="user", text="needle in preview"))), file=file)
    saved = json.loads(defaults.read_text())
    assert defaults.stat().st_mode & 0o077 == 0 and saved["claude"] == "saved"
    assert saved["ollama"] == "custom" and saved["url"] == previous["ollama_url"]
    assert not saved["preferences"]["yolo"] and json.loads(legacy.read_text()) == previous
    assert "claude · saved" in run(lines="/status\n")
    assert "claude · ephemeral" in run("--ephemeral", lines="/model ephemeral\n/status\n")
    assert "claude · saved" in run(lines="/status\n")
    (root / "folder").mkdir()
    run("--session", root / "foreign.jsonl", "--model", "foreign", cwd=root / "folder")
    (root / "alias.jsonl").symlink_to(target)
    (root / "invalid.jsonl").write_text("{}\n")
    with target.open() as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        status = run("--session", "old.jsonl", "--model", "old",
                     lines="/resume needle\n/resume 1\n/status\n")
        assert "Cannot open session" in status and "claude · old" in status, status
    status = run("--resume", "old.jsonl", lines="/resume\n/resume needle\n/resume 1\n/status\n/settings\n/inspect\n")
    assert "foreign" not in status and "Resumed " in status and "claude · saved" in status, status
    assert "Turns: 7" in status and "Sticky skills: false" in status and "Code mode: false" in status
    assert "user: needle in preview" in status and status.count("needle in preview") == 3
    assert "Code mode: false" in run(lines="/settings\n")
    (root / "AGENTS.md").write_text("Snapshot of workspace instructions.")
    run("--session", "prefs.jsonl", "--agents", lines="/settings status-ram off\n/settings mcp off\n")
    (root / "AGENTS.md").unlink()
    with (root / "prefs.jsonl").open("ab") as tail:
        tail.write(b'{"broken":"\xe7\x95')
    status = run("--resume", "prefs.jsonl", lines="/settings\n/inspect\n")
    assert "RAM false" in status and "MCP: false" in status and "Snapshot of workspace" in status
    assert (root / "prefs.jsonl").read_bytes().endswith(b"\n")
    run("--session", "enabled.jsonl", lines="/settings mcp on\n/settings codemode on\n")
    status = run("--resume", "enabled.jsonl", "--no-mcp", "--no-codemode",
                 lines="/settings mcp on\n/settings codemode on\n/settings\n")
    assert status.count("Disabled for this process") == 2 and "Code mode: false · MCP: false" in status
    data = root / ".local/share"
    assert list((data / "habibi/sessions").glob("*.jsonl"))
    old = data / "habibi-blood/sessions"
    old.mkdir(parents=True)
    target.rename(old / "previous.jsonl")
    assert "needle in preview" in run(lines="/resume needle\n")
    print("Private defaults, workspace filtering, locked-session recovery and switch passed")
