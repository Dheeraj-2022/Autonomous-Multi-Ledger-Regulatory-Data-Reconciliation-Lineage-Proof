"""``lp-api``: serve the L00 inspection API, or write its OpenAPI document.

    lp-api serve   [--repo-root DIR] [--host 127.0.0.1] [--port 8700]
    lp-api openapi [--repo-root DIR] --out apps/workbench/src/api/openapi.json

``--repo-root`` defaults to ``$LP_REPO_ROOT``, else the current directory. ``openapi`` is the
only command that writes a file, and only where it is told to; this module is the one
exemption from the read-only AST test.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import uvicorn
from fastapi import FastAPI

from ledgerproof.api.app import create_app
from ledgerproof.api.settings import ApiSettings

DEFAULT_HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8700


def openapi_text(app: FastAPI) -> str:
    """The OpenAPI document as stable text: sorted keys, two-space indent, final newline."""
    return json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _settings(repo_root: str | None) -> ApiSettings:
    root = repo_root or os.environ.get("LP_REPO_ROOT") or str(Path.cwd())
    return ApiSettings.for_repo(Path(root))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lp-api", description=__doc__.split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="serve the read-only API")
    serve.add_argument("--repo-root")
    serve.add_argument("--host", default=DEFAULT_HOST)
    serve.add_argument("--port", type=int, default=DEFAULT_PORT)
    spec = commands.add_parser("openapi", help="write the OpenAPI document")
    spec.add_argument("--repo-root")
    spec.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        settings = _settings(args.repo_root)
    except ValueError as exc:
        sys.stderr.write(f"lp-api: {exc}\n")
        return 2
    app = create_app(settings)
    if args.command == "openapi":
        out: Path = args.out
        out.write_bytes(openapi_text(app).encode("utf-8"))
        sys.stdout.write(f"wrote {out}\n")
        return 0
    if not is_loopback(args.host):
        sys.stderr.write(
            f"lp-api: WARNING: binding {args.host}, not loopback. This API has no auth and is "
            "not hardened for exposure (ADR-0006).\n"
        )
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
