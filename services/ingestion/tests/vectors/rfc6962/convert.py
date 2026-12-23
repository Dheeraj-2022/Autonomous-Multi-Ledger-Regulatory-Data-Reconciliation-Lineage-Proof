"""Writes ``rfc6962_ct.json`` from a checkout of the upstream repository (see ``NOTICE.md``).

It only changes the encoding: Go hex literals and base64 JSON fields become lowercase hex.

Run: ``uv run --frozen python -I <this file> <upstream checkout> <output file>``
"""

from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

COMMIT = "6287513ca898db91fa5e4b151c7a4622714dac2c"


def _hex_literals(source: str, function: str) -> list[str]:
    """The ``hd("...")`` arguments inside one Go function of ``constants.go``."""
    body = source.split(f"func {function}()", 1)[1].split("\n}\n", 1)[0]
    return re.findall(r'hd\("([0-9a-f]*)"\)', body)


def _hex(value: str | None) -> str:
    return base64.b64decode(value or "").hex()


def _probe(path: Path, repository: Path) -> dict[str, object]:
    probe = json.loads(path.read_text(encoding="utf-8"))
    return {
        "file": path.relative_to(repository).as_posix(),
        "leaf_index": probe["leafIdx"],
        "tree_size": probe["treeSize"],
        "root": _hex(probe["root"]),
        "leaf_hash": _hex(probe["leafHash"]),
        "path": [_hex(node) for node in probe["proof"] or []],
        "valid": not probe["wantErr"],
    }


def main(repository: Path, output: Path) -> None:
    constants = (repository / "testonly" / "constants.go").read_text(encoding="utf-8")
    probes = sorted((repository / "testdata" / "inclusion").rglob("*.json"))
    document = {
        "source": "https://github.com/transparency-dev/merkle",
        "commit": COMMIT,
        "licence": "Apache-2.0, Copyright 2019 Google LLC. All Rights Reserved.",
        "files": ["testonly/constants.go", "testdata/inclusion/**/*.json"],
        "note": (
            "Converted by script from Go hex literals and base64 JSON to hex; values unchanged."
        ),
        "leaf_inputs": _hex_literals(constants, "LeafInputs"),
        # ``RootHashes`` names the empty root by a function call, so it is read separately.
        "roots_by_size": _hex_literals(constants, "EmptyRootHash")
        + _hex_literals(constants, "RootHashes"),
        "inclusion_probes": [_probe(path, repository) for path in probes],
    }
    output.write_bytes((json.dumps(document, indent=1) + "\n").encode())


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
