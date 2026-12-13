"""Import contracts must actually bite: a contract that cannot fail proves nothing.

The canaries copy the REAL `agents-no-db-drivers` section from `.importlinter` into a
throwaway config over a tiny namespace tree, plant a violation, and expect BROKEN.
"""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AGENT_SECTION = "importlinter:contract:agents-no-db-drivers"


def _lint_imports() -> str:
    exe = Path(sys.executable).parent / ("lint-imports.exe" if os.name == "nt" else "lint-imports")
    assert exe.is_file(), exe
    return str(exe)


def _run(config: Path, *, pythonpath: Path, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(pythonpath)}
    return subprocess.run(
        [_lint_imports(), "--config", str(config), "--no-cache"],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _real_config() -> configparser.ConfigParser:
    parser = configparser.ConfigParser()
    parser.read(ROOT / ".importlinter", encoding="utf-8")
    return parser


def _canary(tmp_path: Path, files: dict[str, str]) -> Path:
    """Write a namespace tree + a config holding the real agent contract."""
    src = tmp_path / "src"
    for rel, body in files.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    real = _real_config()
    canary = configparser.ConfigParser()
    roots = sorted({"ledgerproof." + rel.split("/")[1] for rel in files})
    canary["importlinter"] = {
        "root_packages": "\n" + "\n".join(roots),
        "include_external_packages": "True",
    }
    canary[AGENT_SECTION] = dict(real[AGENT_SECTION])
    config = tmp_path / "canary.ini"
    with config.open("w", encoding="utf-8") as fh:
        canary.write(fh)
    return config


def test_real_contracts_are_all_kept() -> None:
    proc = _run(ROOT / ".importlinter", pythonpath=ROOT, cwd=ROOT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 broken" in proc.stdout
    for contract in (
        "agents-no-db-drivers",
        "core-is-leaf",
        "libs-not-services",
        "prod-no-testing",
    ):
        assert _real_config().has_section(f"importlinter:contract:{contract}")


@pytest.mark.parametrize("driver", ["sqlite3", "duckdb", "psycopg", "sqlalchemy", "boto3"])
def test_agent_contract_forbids_driver(driver: str) -> None:
    forbidden = _real_config()[AGENT_SECTION]["forbidden_modules"].split()
    assert driver in forbidden


def test_agents_contract_rejects_direct_db_driver_import(tmp_path: Path) -> None:
    config = _canary(
        tmp_path,
        {
            "ledgerproof/investigator/__init__.py": "",
            "ledgerproof/investigator/leak.py": "import sqlite3\n",
        },
    )
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode != 0, proc.stdout
    assert "BROKEN" in proc.stdout
    assert "ledgerproof.investigator.leak -> sqlite3" in proc.stdout


def test_agents_contract_rejects_indirect_db_driver_import(tmp_path: Path) -> None:
    config = _canary(
        tmp_path,
        {
            "ledgerproof/investigator/__init__.py": "",
            "ledgerproof/investigator/tools.py": "from ledgerproof.helper import store\n",
            "ledgerproof/helper/__init__.py": "",
            "ledgerproof/helper/store.py": "import sqlite3\n",
        },
    )
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode != 0, proc.stdout
    assert "BROKEN" in proc.stdout


def test_agents_contract_passes_clean_tree(tmp_path: Path) -> None:
    config = _canary(
        tmp_path,
        {
            "ledgerproof/investigator/__init__.py": "",
            "ledgerproof/investigator/ok.py": "import decimal\n",
        },
    )
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
