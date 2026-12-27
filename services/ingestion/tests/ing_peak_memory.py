"""How much the parent's memory grows while it handles one reply, in a fresh process.

Usage: ``ing_peak_memory.py CONTRACT CHUNK REPLY``: the contract as JSON, the chunk the parent
sent, and the child's reply. It does what ``ProcessRecordCore.decode`` does around the child:
frames the chunk, bounds the reply, and checks it. Prints the outcome and the growth in bytes,
the parent's own framing included. ``tracemalloc`` would not see memory held by a native
parser; the process's own figures do.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode import client
from ledgerproof.ingestion.errors import IngestError, ReasonCode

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


def main(contract_path: str, chunk_path: str, reply_path: str) -> None:
    contract = SourceContract.model_validate_json(Path(contract_path).read_bytes())
    chunk = Path(chunk_path).read_bytes()
    data = Path(reply_path).read_bytes()
    before, _ = memory()
    try:
        expected = client.expect_reply(chunk, contract)
        if len(data) > client._reply_bound(len(chunk), expected, contract):
            raise IngestError(ReasonCode.DECODER_OVERSIZE)
        client.check_reply(data, expected)
        outcome = "ACCEPTED"
    except IngestError as error:
        outcome = error.code.value
    sys.stdout.write(f"{outcome} {memory()[1] - before}\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3])
