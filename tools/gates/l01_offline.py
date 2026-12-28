"""Run ``lpi-verify`` with networking and process creation refused (gate-L01 ``clean_verify``).

An audit hook (PEP 578) is installed before the checker is imported: any socket, name lookup
or new process the checker attempted would raise, and the verdict could not be VERIFIED. It
cannot be lifted once installed, so this runs in a process of its own, isolated from the
environment and the working directory::

    python -I tools/gates/l01_offline.py record BUNDLE --trust-key FP [--allow-dev-key]

The checker's one line of JSON goes to stdout as it is; the notice that the hook is on goes
to stderr. Exit codes are ``lpi-verify``'s own.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from typing import Final

OFFLINE_NOTICE: Final = "offline: sockets, name lookups and new processes are refused\n"
_REFUSED: Final = (
    "socket.",
    "subprocess.",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.fork",
    "os.startfile",
    "urllib.Request",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "ctypes.dlopen",
)


def refuse_network(event: str, _args: tuple[object, ...]) -> None:
    """The audit hook: an event that could reach the network or start a process raises."""
    if event.startswith(_REFUSED):
        message = f"offline: {event} refused"
        raise PermissionError(message)


def main(argv: Sequence[str]) -> int:  # pragma: no cover - installs a hook for good: subprocess
    sys.addaudithook(refuse_network)
    sys.stderr.write(OFFLINE_NOTICE)
    from ledgerproof.ingestion.proof import cli  # noqa: PLC0415 - only after the hook is on

    return cli.main(list(argv))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
