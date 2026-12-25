"""The decoder child: one request on stdin, one reply on stdout, then exit.

It parses hostile bytes, so it is given no key and no environment. It limits its own memory
before it reads anything. It still runs as the parent's user: filesystem isolation is Phase 4,
and so are the network and system-call sandbox.

``--max-rss-bytes`` is not resident memory. It limits address space on Linux and committed
memory on Windows.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from typing import BinaryIO, Final

import pyarrow as pa

from ledgerproof.ingestion.decode.protocol import encode_reply, read_request
from ledgerproof.ingestion.decode.reference import ReferenceRecordCore
from ledgerproof.ingestion.errors import IngestError

EXIT_NO_LIMIT: Final = 70
EXIT_MEMORY: Final = 71
EXIT_BAD_REQUEST: Final = 72


def _limit_from(argv: Sequence[str]) -> int | None:
    match argv:
        case ["--max-rss-bytes", text] if text.isdecimal():
            return int(text) or None
    return None


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _PROCESS_MEMORY: Final = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    _EXTENDED_LIMITS: Final = 9  # JobObjectExtendedLimitInformation

    class _BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _BasicLimits),
            ("IoInfo", ctypes.c_ulonglong * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    def apply_memory_limit(max_bytes: int) -> bool:
        """Limit this process for good; ``False`` if the system refuses.

        The job handle is never closed: the limit lasts as long as the process.
        """
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
        )
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.GetCurrentProcess.argtypes = ()
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE

        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _PROCESS_MEMORY
        limits.ProcessMemoryLimit = max_bytes
        job = kernel32.CreateJobObjectW(None, None)
        return bool(
            job
            and kernel32.SetInformationJobObject(
                job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            )
            and kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess())
        )

else:
    import resource

    def apply_memory_limit(max_bytes: int) -> bool:
        """Limit this process for good; ``False`` if the system refuses."""
        try:
            resource.setrlimit(resource.RLIMIT_AS, (max_bytes, max_bytes))
        except (OSError, ValueError, OverflowError):
            return False
        return True


def run(
    argv: Sequence[str], stdin: BinaryIO, stdout: BinaryIO, limit: Callable[[int], bool]
) -> int:
    """The whole child, given its streams. Returns the exit code."""
    try:
        max_bytes = _limit_from(argv)
        if max_bytes is None or not limit(max_bytes):
            return EXIT_NO_LIMIT
        try:
            contract, chunk = read_request(stdin)
        except (IngestError, ValueError):
            return EXIT_BAD_REQUEST
        result = ReferenceRecordCore().decode(chunk, contract)
        stdout.write(encode_reply(result, [field.name for field in contract.fields]))
        stdout.flush()
    except MemoryError:  # pyarrow's own allocation failure is one too
        return EXIT_MEMORY
    return 0


def main() -> int:
    # The default allocators reserve far more address space than they use.
    pa.set_memory_pool(pa.system_memory_pool())
    return run(sys.argv[1:], sys.stdin.buffer, sys.stdout.buffer, apply_memory_limit)


if __name__ == "__main__":
    sys.exit(main())
