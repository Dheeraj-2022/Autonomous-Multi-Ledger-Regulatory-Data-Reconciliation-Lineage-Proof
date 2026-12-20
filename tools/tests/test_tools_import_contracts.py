"""Import contracts must actually bite: a contract that cannot fail proves nothing.

The canaries copy a REAL contract section from `.importlinter` into a throwaway config over
a tiny namespace tree, plant a violation, and expect BROKEN.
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


def _canary(tmp_path: Path, files: dict[str, str], section: str = AGENT_SECTION) -> Path:
    """Write a namespace tree + a config holding one real contract (default: the agents')."""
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
    canary[section] = dict(real[section])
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
        "oracle-independent",
        "casebook-independent",
        "golden-from-ground-truth",
        "generator-independent",
        "verify-own-reader",
        "api-read-only",
    ):
        assert _real_config().has_section(f"importlinter:contract:{contract}")


API_SECTION = "importlinter:contract:api-read-only"


@pytest.mark.parametrize("imported", ["sqlite3", "psycopg", "subprocess", "temporalio", "boto3"])
def test_api_read_only_contract_rejects_import(tmp_path: Path, imported: str) -> None:
    """ADR-0006: the L00 inspection API never opens a DB, a workflow client or a process."""
    config = _canary(
        tmp_path,
        {
            "ledgerproof/api/__init__.py": "",
            "ledgerproof/api/leak.py": f"import {imported}\n",
        },
        API_SECTION,
    )
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode != 0, proc.stdout
    assert f"ledgerproof.api.leak -> {imported}" in " ".join(proc.stdout.split())


def test_api_read_only_contract_passes_clean_tree(tmp_path: Path) -> None:
    config = _canary(
        tmp_path,
        {"ledgerproof/api/__init__.py": "", "ledgerproof/api/ok.py": "import decimal\n"},
        API_SECTION,
    )
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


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


INDEPENDENCE = {
    "oracle": "importlinter:contract:oracle-independent",
    "casebook": "importlinter:contract:casebook-independent",
    "golden": "importlinter:contract:golden-from-ground-truth",
    "chaos_generator": "importlinter:contract:generator-independent",
    "verify": "importlinter:contract:verify-own-reader",
}


@pytest.mark.parametrize(
    ("author", "imported"),
    [
        ("oracle", "ledgerproof.testing.chaos_generator.fees"),
        ("oracle", "ledgerproof.testing.casebook.model"),
        ("oracle", "ledgerproof.testing.verify.compare"),
        ("oracle", "pyarrow"),
        ("oracle", "ledgerproof.testing.golden.build"),
        ("casebook", "ledgerproof.testing.golden.build"),
        ("golden", "ledgerproof.testing.oracle.checks"),
        ("golden", "ledgerproof.testing.casebook.model"),
        ("golden", "ledgerproof.testing.verify.compare"),
        ("golden", "duckdb"),
        ("casebook", "ledgerproof.testing.oracle.checks"),
        ("casebook", "ledgerproof.testing.chaos_generator.fees"),
        ("casebook", "duckdb"),
        ("chaos_generator", "ledgerproof.testing.oracle.checks"),
        ("chaos_generator", "ledgerproof.testing.casebook.model"),
        ("chaos_generator", "ledgerproof.testing.verify.compare"),
        ("chaos_generator", "duckdb"),
        ("verify", "ledgerproof.testing.chaos_generator.fees"),
        ("verify", "ledgerproof.testing.golden.build"),
        ("verify", "ledgerproof.testing.casebook.model"),
    ],
)
def test_independence_contracts_reject_a_shared_import(
    tmp_path: Path, author: str, imported: str
) -> None:
    """Plan A9, both directions: the oracle and the casebook must not lean on another
    implementation, the generator must not lean on a reconciler to make its labels, verify
    reads the manifest with its own reader, and golden labels come from the generator's
    ground truth, never from a reconciler."""
    files = {
        "ledgerproof/testing/__init__.py": "",
        f"ledgerproof/testing/{author}/__init__.py": "",
        f"ledgerproof/testing/{author}/leak.py": f"import {imported}\n",
    }
    for package in ("chaos_generator", "casebook", "oracle", "verify", "golden"):
        files.setdefault(f"ledgerproof/testing/{package}/__init__.py", "")
    files["ledgerproof/testing/chaos_generator/fees.py"] = ""
    files["ledgerproof/testing/casebook/model.py"] = ""
    files["ledgerproof/testing/oracle/checks.py"] = ""
    files["ledgerproof/testing/verify/compare.py"] = ""
    files["ledgerproof/testing/golden/build.py"] = ""
    config = _canary(tmp_path, files, INDEPENDENCE[author])
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode != 0, proc.stdout
    report = " ".join(proc.stdout.split())  # import-linter wraps long lines
    assert f"ledgerproof.testing.{author}.leak -> {imported}" in report


@pytest.mark.parametrize("author", sorted(INDEPENDENCE))
def test_independence_contracts_pass_a_clean_tree(tmp_path: Path, author: str) -> None:
    files = {
        "ledgerproof/testing/__init__.py": "",
        f"ledgerproof/testing/{author}/__init__.py": "",
        f"ledgerproof/testing/{author}/ok.py": "import decimal\nimport ledgerproof.core\n",
        "ledgerproof/core/__init__.py": "",
    }
    for package in ("chaos_generator", "casebook", "oracle", "verify", "golden"):
        files.setdefault(f"ledgerproof/testing/{package}/__init__.py", "")
    config = _canary(tmp_path, files, INDEPENDENCE[author])
    proc = _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
