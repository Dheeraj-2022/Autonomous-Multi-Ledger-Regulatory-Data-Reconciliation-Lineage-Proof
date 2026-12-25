"""How much the parent's memory grows while it refuses a forged reply, in a fresh process.

Usage: ``ing_peak_memory.py REPLY_PATH RECORDS``. Prints the reason code and the growth in
bytes. ``tracemalloc`` would not see memory held by a native parser; the process's own
figures do.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ledgerproof.ingestion.decode.frames import encode_frame, split_records
from ledgerproof.ingestion.decode.protocol import decode_reply
from ledgerproof.ingestion.errors import IngestError

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = (
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("Unused", ctypes.c_size_t * 6),
        )

    def memory() -> tuple[int, int]:
        """Now and at the peak, in bytes."""
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.K32GetProcessMemoryInfo.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(_Counters),
            wintypes.DWORD,
        )
        counters = _Counters(cb=ctypes.sizeof(_Counters))
        ok = kernel32.K32GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        if not ok:
            raise OSError("no memory counters")
        return counters.WorkingSetSize, counters.PeakWorkingSetSize

else:

    def memory() -> tuple[int, int]:
        """Now and at the peak, in bytes."""
        lines = Path("/proc/self/status").read_text(encoding="ascii").splitlines()
        status = dict(line.split(":", 1) for line in lines)
        now, peak = (int(status[name].split()[0]) * 1024 for name in ("VmRSS", "VmHWM"))
        return now, peak


def main(path: str, records: int) -> None:
    chunk = encode_frame([]) * records
    spans = tuple(span for span, _ in split_records(chunk, 1, (0,)))
    data = Path(path).read_bytes()
    before, _ = memory()
    try:
        decode_reply(data, spans=spans, fields=["id"])
        outcome = "ACCEPTED"
    except IngestError as error:
        outcome = error.code.value
    sys.stdout.write(f"{outcome} {memory()[1] - before}\n")


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
