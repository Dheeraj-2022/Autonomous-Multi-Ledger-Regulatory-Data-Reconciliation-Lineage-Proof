"""Audit locked dependencies for known vulnerabilities (``make audit``).

Python: ``uv export`` writes every locked third-party package, with hashes, from all
workspace members and dependency groups; ``pip-audit`` checks that exact set without
resolving anything itself (``--disable-pip --require-hashes``). JavaScript: ``pnpm audit``
over ``pnpm-lock.yaml``, failing on high or critical advisories.

Both audits always run, so a Python finding cannot hide a JavaScript one. Exit 0 only if
both are clean; 1 on any finding or failure; 2 if a required tool is missing.

Waivers (``tools/audit-waivers.json``) are reviewed, time-boxed exceptions for a Python
advisory that has no fixed release yet. Each names the advisory, the exact locked
``package==version`` it covers, a reason, the day it was approved and an expiry at most
90 days later. An invalid or expired waiver fails the audit before anything runs; a
waiver whose ``package==version`` is no longer locked fails it as stale, so it is removed
when the fix lands. Only live waivers reach pip-audit, as ``--ignore-vuln``.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ledgerproof.core.clock import Clock, SystemClock

ROOT = Path(__file__).resolve().parents[1]
WAIVERS = ROOT / "tools" / "audit-waivers.json"
WAIVER_SCHEMA = "audit-waivers.v1"
MAX_WAIVER_DAYS = 90
_WAIVER_FIELDS = ("id", "package", "version", "reason", "approved", "expires")

Runner = Callable[[list[str], Path], int]
Which = Callable[[str], str | None]


class WaiverError(ValueError):
    """The waiver file is malformed, or a waiver in it is expired or too long."""


@dataclass(frozen=True, slots=True)
class Waiver:
    id: str
    package: str
    version: str
    reason: str
    approved: date
    expires: date


def _waiver_date(raw: dict[str, str], field: str) -> date:
    try:
        return date.fromisoformat(raw[field])
    except ValueError as exc:
        raise WaiverError(f"waiver {raw['id']}: {field} is not an ISO date") from exc


def _parse_waiver(raw: object, today: date) -> Waiver:
    if not isinstance(raw, dict):
        raise WaiverError("each waiver must be an object")
    unknown = sorted(set(raw) - set(_WAIVER_FIELDS))
    if unknown:
        raise WaiverError(f"waiver has unknown field(s): {', '.join(unknown)}")
    for field in _WAIVER_FIELDS:
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip():
            raise WaiverError(f"waiver {raw.get('id', '?')}: {field} must be a non-empty string")
    fields: dict[str, str] = {k: str(raw[k]) for k in _WAIVER_FIELDS}
    approved = _waiver_date(fields, "approved")
    expires = _waiver_date(fields, "expires")
    wid = fields["id"]
    if approved > today:
        raise WaiverError(f"waiver {wid}: approved in the future ({approved})")
    if expires <= today:
        raise WaiverError(f"waiver {wid}: expired on {expires}; renew it or fix the package")
    if (expires - approved).days > MAX_WAIVER_DAYS:
        raise WaiverError(f"waiver {wid}: runs more than {MAX_WAIVER_DAYS} days after approval")
    return Waiver(wid, fields["package"], fields["version"], fields["reason"], approved, expires)


def load_waivers(path: Path, today: date) -> list[Waiver]:
    """Every waiver in ``path``, all valid on ``today``; no file means no waivers."""
    if not path.exists():
        return []
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("schema") != WAIVER_SCHEMA:
        raise WaiverError(f"{path.name}: schema must be {WAIVER_SCHEMA!r}")
    raws = doc.get("waivers")
    if not isinstance(raws, list):
        raise WaiverError(f"{path.name}: waivers must be a list")
    waivers = [_parse_waiver(raw, today) for raw in raws]
    ids = [w.id for w in waivers]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise WaiverError(f"duplicate waiver id(s): {', '.join(dupes)}")
    return waivers


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_pins(requirements: str) -> set[str]:
    """``name==version`` for every pinned line of a ``uv export``, names normalized."""
    pins: set[str] = set()
    for line in requirements.splitlines():
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)", line)
        if m:
            pins.add(f"{_normalize(m.group(1))}=={m.group(2)}")
    return pins


def run(argv: list[str], cwd: Path) -> int:
    return subprocess.run(argv, cwd=cwd, check=False).returncode


def export_argv(uv: str, output: Path) -> list[str]:
    return [
        uv,
        "export",
        "--frozen",
        "--all-packages",
        "--all-groups",
        "--no-emit-workspace",
        "--format",
        "requirements-txt",
        "--no-header",
        "--quiet",
        "--output-file",
        str(output),
    ]


def pip_audit_argv(requirements: Path, ignore: Sequence[str] = ()) -> list[str]:
    argv = [
        sys.executable,
        "-m",
        "pip_audit",
        "--strict",
        "--disable-pip",
        "--require-hashes",
        "--progress-spinner",
        "off",
        "--requirement",
        str(requirements),
    ]
    for vuln in ignore:
        argv += ["--ignore-vuln", vuln]
    return argv


def pnpm_audit_argv(pnpm: str) -> list[str]:
    return [pnpm, "audit", "--audit-level", "high"]


def main(
    argv: list[str] | None = None,
    *,
    root: Path = ROOT,
    runner: Runner = run,
    which: Which = shutil.which,
    waivers: Path = WAIVERS,
    clock: Clock | None = None,
) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args:
        print("usage: python -m tools.audit", file=sys.stderr)
        return 2
    try:
        live = load_waivers(waivers, (clock or SystemClock()).now().date())  # UTC day
    except (WaiverError, json.JSONDecodeError) as exc:
        print(f"audit: {exc}", file=sys.stderr)
        return 1
    tools: dict[str, str] = {}
    for name in ("uv", "pnpm"):
        found = which(name)
        if found is None:
            print(f"audit: {name} not found on PATH", file=sys.stderr)
            return 2
        tools[name] = found

    with tempfile.TemporaryDirectory(prefix="lp-audit-") as tmp:
        requirements = Path(tmp) / "requirements.txt"
        if runner(export_argv(tools["uv"], requirements), root) != 0:
            print("audit: uv export failed", file=sys.stderr)
            return 1
        pins = locked_pins(requirements.read_text(encoding="utf-8"))
        stale = [w for w in live if f"{_normalize(w.package)}=={w.version}" not in pins]
        for w in stale:
            print(
                f"audit: stale waiver {w.id}: {w.package} {w.version} is no longer locked;"
                " remove it from tools/audit-waivers.json",
                file=sys.stderr,
            )
        for w in live:
            if w not in stale:
                print(f"audit: waived {w.id} ({w.package} {w.version}) until {w.expires}")
        python_ok = runner(pip_audit_argv(requirements, [w.id for w in live]), root) == 0
        python_ok = python_ok and not stale
    javascript_ok = runner(pnpm_audit_argv(tools["pnpm"]), root) == 0

    verdict = {True: "OK", False: "FAILED"}
    print(f"audit: python {verdict[python_ok]}, javascript {verdict[javascript_ok]}")
    return 0 if python_ok and javascript_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
