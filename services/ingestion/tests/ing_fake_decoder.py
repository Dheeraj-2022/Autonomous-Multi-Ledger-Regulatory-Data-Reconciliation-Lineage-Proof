"""A misbehaving stand-in for the decoder child, for testing the parent's checks.

Usage: ``ing_fake_decoder.py MODE [PATH]``. It runs with ``-I`` and an empty environment.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def open_descriptors() -> list[int] | None:
    """Every open file descriptor, on POSIX. Windows has no such list."""
    folder = Path("/proc/self/fd")
    if not folder.is_dir():
        return None
    listed = [int(entry.name) for entry in folder.iterdir()]
    found = []
    for number in sorted(listed):
        try:
            os.fstat(number)  # the one that listed the folder is closed again
        except OSError:
            continue
        found.append(number)
    return found


def main(mode: str, path: str) -> int:
    if mode == "environment":
        seen = {"environment": sorted(os.environ), "descriptors": open_descriptors()}
        Path(path).write_text(json.dumps(seen), encoding="utf-8")
        return 3
    if mode == "abort":
        os.abort()
    if mode == "late-linger":  # uses up most of the time, then behaves as "linger"
        time.sleep(3)
        os.close(1)
        time.sleep(30)
    if mode == "sleep":
        time.sleep(30)
    if mode == "linger":  # says nothing more, but does not exit
        os.close(1)
        time.sleep(30)
    sys.stdin.buffer.read()
    if mode == "flood":
        while True:
            sys.stdout.buffer.write(bytes(65536))
    if mode == "reply":
        sys.stdout.buffer.write(Path(path).read_bytes())
        return 0
    return int(mode.removeprefix("exit="))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""))
