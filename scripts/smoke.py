#!/usr/bin/env python3
"""Measure idle resident memory and startup to the first interactive prompt on Linux."""
import os
from pathlib import Path
import pty
import select
import statistics
import subprocess
import sys
import tempfile
import termios
import time


def measure(binary):
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(HOME=tmp, PATH=os.environ["PATH"], TERM="xterm-256color")
        master, slave = pty.openpty()
        try:
            termios.tcsetwinsize(slave, (24, 100))
            initial = termios.tcgetattr(slave)
            start = time.perf_counter_ns()
            p = subprocess.Popen([binary, "--provider", "ollama", "--no-mcp"], env=env,
                                 cwd=tmp, stdin=slave, stdout=slave, stderr=slave)
            try:
                def until(marker):
                    output = bytearray()
                    deadline = time.monotonic() + 5
                    while marker not in output:
                        assert select.select([master], [], [], max(0, deadline - time.monotonic()))[0], output[-500:]
                        output.extend(os.read(master, 65536))
                    return output

                frame = until(b"\x1b[?2004h")
                ms = (time.perf_counter_ns() - start) / 1e6
                assert b"Prompt" in frame and b"Ready" in frame and b"\x1b[?1049h" in frame
                status = Path(f"/proc/{p.pid}/status").read_text()
                kb = next(int(line.split()[1]) for line in status.splitlines() if line.startswith("VmRSS:"))
                os.write(master, b"/quit\r")
                until(b"\x1b[?1049l")
                assert p.wait(3) == 0 and termios.tcgetattr(slave) == initial
                return ms, kb / 1024
            finally:
                p.kill()
                p.wait()
        finally:
            os.close(master)
            os.close(slave)


if __name__ == "__main__":
    binary = Path(sys.argv[1] if len(sys.argv) > 1 else "blood/habibi").resolve()
    measure(binary)
    times, memory = zip(*(measure(binary) for _ in range(5)))
    print(f"{binary.stat().st_size / 2**20:.2f} MiB executable, {statistics.median(memory):.2f} MiB idle RSS, "
          f"{statistics.median(times):.2f} ms to first prompt (warm median of five)")
