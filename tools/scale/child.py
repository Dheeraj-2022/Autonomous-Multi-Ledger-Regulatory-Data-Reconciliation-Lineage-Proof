"""Run one L00 CLI in-process and record this process's peak RSS (plan D5).

``python -m tools.scale.child --rss-out PATH -- lp-chaos generate --seed 42 ...``

The CLI's ``main()`` runs in this process. On exit, even after an exception, the process
writes ``{"exit_code": n, "peak_rss_bytes": n}`` to PATH. Peak RSS comes from the stdlib
only (no new dependency):

* Linux: ``getrusage`` ``ru_maxrss`` (KiB), the larger of this process and its children,
  so process-pool workers count too.
* Windows: ``GetProcessMemoryInfo`` ``PeakWorkingSetSize`` of this process. Pool workers
  are not counted, which is why scale runs use ``--evidence none`` (plan D4).
"""

from __future__ import annotations

import argparse
import ctypes
import importlib
import json
import os
import platform
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, cast

from tools.scale.core import RunnerInfo

Entry = Callable[[list[str]], int]
ENTRY_POINTS: Final[dict[str, str]] = {
    "lp-chaos": "ledgerproof.testing.chaos_generator.cli:main",
    "lp-verify": "ledgerproof.testing.verify.cli:main",
}
_KIB: Final = 1024
EX_USAGE: Final = 64


if sys.platform == "win32":
    from ctypes import wintypes

    class _ProcessMemoryCounters(ctypes.Structure):
        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        )

    class _MemoryStatusEx(ctypes.Structure):
        _fields_ = (
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        )

    # Private WinDLL instances with declared signatures: a 64-bit pseudo-handle overflows
    # ctypes' default int argument, and the shared ctypes.windll objects stay untouched.
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    _kernel32.GetCurrentProcess.argtypes = ()
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.GlobalMemoryStatusEx.argtypes = (ctypes.c_void_p,)
    _kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    _psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
    _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    def peak_rss_bytes() -> int:
        """Peak working set of this process (pool workers not included)."""
        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        process = _kernel32.GetCurrentProcess()
        if not _psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return int(counters.PeakWorkingSetSize)

    def mem_total_bytes() -> int | None:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(status)
        if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.ullTotalPhys)

else:
    import resource

    def peak_rss_bytes() -> int:
        """The larger peak of this process and its waited-for children."""
        own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        children = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        unit = 1 if sys.platform == "darwin" else _KIB  # macOS reports bytes, Linux KiB
        return max(own, children) * unit

    def mem_total_bytes() -> int | None:
        pages = os.sysconf("SC_PHYS_PAGES")
        size = os.sysconf("SC_PAGE_SIZE")
        return pages * size if pages > 0 and size > 0 else None


def _existing(path: Path) -> Path:
    """The nearest existing ancestor of an absolute path (the drive or root always exists)."""
    return next(candidate for candidate in (path, *path.parents) if candidate.exists())


def runner_info(out: Path) -> RunnerInfo:
    """This machine, for the report: OS, CPUs, RAM, and free disk where ``out`` will live."""
    return RunnerInfo(
        os=platform.system(),
        cpu_count=os.cpu_count() or 0,
        mem_total_bytes=mem_total_bytes(),
        disk_free_bytes=shutil.disk_usage(_existing(out.resolve())).free,
    )


def _exit_code(exc: SystemExit) -> int:
    if exc.code is None:
        return 0
    return exc.code if isinstance(exc.code, int) else 1


def run_child(entry: Entry, args: list[str], rss_out: Path) -> int:
    """Run ``entry(args)`` and write its exit code and this process's peak RSS to ``rss_out``.

    The record is written even when ``entry`` raises; the exception then propagates.
    """
    code = 1
    try:
        code = entry(args)
    except SystemExit as exc:
        code = _exit_code(exc)
    finally:
        record = {"exit_code": code, "peak_rss_bytes": peak_rss_bytes()}
        rss_out.write_text(json.dumps(record), encoding="utf-8")
    return code


def resolve(cli: str) -> Entry:
    module, _, function = ENTRY_POINTS[cli].partition(":")
    return cast("Entry", getattr(importlib.import_module(module), function))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.scale.child")
    parser.add_argument("--rss-out", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(sys.argv[1:] if argv is None else list(argv))
    command: list[str] = list(args.command)
    if command[:1] == ["--"]:
        command = command[1:]
    if not command or command[0] not in ENTRY_POINTS:
        sys.stderr.write(f"tools.scale.child: runs only {', '.join(ENTRY_POINTS)}\n")
        return EX_USAGE
    return run_child(resolve(command[0]), command[1:], args.rss_out)


if __name__ == "__main__":
    raise SystemExit(main())
