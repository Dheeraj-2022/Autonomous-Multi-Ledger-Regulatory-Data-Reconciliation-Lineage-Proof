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
    assert "14 kept, 0 broken" in proc.stdout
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
        "l01-driver-isolation",
        "l01-verify-standalone",
        "l01-no-llm",
        "workflows-deterministic",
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


L01_DRIVERS = "importlinter:contract:l01-driver-isolation"
L01_VERIFY = "importlinter:contract:l01-verify-standalone"
L01_NO_LLM = "importlinter:contract:l01-no-llm"

L01_PACKAGES = (
    "core",
    "testing",
    "mcp_tools",
    "ingestion",
    "matcher",
    "investigator",
    "policy",
    "lineage",
    "api",
    "workflows",
)


def _l01_tree(planted: dict[str, str]) -> dict[str, str]:
    """Every root package plus the ingestion skeleton, then the planted modules."""
    files = {f"ledgerproof/{name}/__init__.py": "" for name in L01_PACKAGES}
    for sub in ("proof", "connectors", "store"):
        files[f"ledgerproof/ingestion/{sub}/__init__.py"] = ""
    for rel in planted:
        parts = rel.split("/")
        for depth in range(3, len(parts)):
            files.setdefault("/".join([*parts[:depth], "__init__.py"]), "")
    return {**files, **planted}


def _lint_l01(
    tmp_path: Path, planted: dict[str, str], section: str
) -> subprocess.CompletedProcess[str]:
    config = _canary(tmp_path, _l01_tree(planted), section)
    return _run(config, pythonpath=tmp_path / "src", cwd=tmp_path)


def _assert_broken(proc: subprocess.CompletedProcess[str], chain: str) -> None:
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "BROKEN" in proc.stdout, proc.stdout + proc.stderr
    assert chain in " ".join(proc.stdout.split()), proc.stdout


@pytest.mark.parametrize(
    ("module", "driver"),
    [
        # siblings that do not exist yet are covered too
        ("ingestion.capture.leak", "psycopg"),
        ("ingestion.activities", "boto3"),
        ("ingestion.capture.leak", "botocore"),
        ("ingestion.decode.leak", "oracledb"),
        ("ingestion.proof.leak", "psycopg"),
        # an allowed module is allowed its own drivers only
        ("ingestion.store.leak", "oracledb"),
        ("ingestion.connectors.leak", "boto3"),
        ("ingestion.connectors.leak", "botocore"),
        # drivers L01 does not use have no allowed home at all
        ("ingestion.capture.leak", "psycopg2"),
        ("ingestion.store.leak", "psycopg2"),
        ("ingestion.store.leak", "psycopg_pool"),
        ("ingestion.connectors.leak", "psycopg_pool"),
        ("ingestion.connectors.leak", "asyncpg"),
        ("ingestion.store.leak", "sqlalchemy"),
        ("ingestion.connectors.leak", "sqlalchemy"),
        ("ingestion.store.leak", "minio"),
        ("ingestion.proof.leak", "minio"),
    ],
)
def test_l01_driver_isolation_bites(tmp_path: Path, module: str, driver: str) -> None:
    rel = "ledgerproof/" + module.replace(".", "/") + ".py"
    proc = _lint_l01(tmp_path, {rel: f"import {driver}\n"}, L01_DRIVERS)
    _assert_broken(proc, f"ledgerproof.{module} -> {driver}")


def test_l01_driver_isolation_follows_indirect_imports(tmp_path: Path) -> None:
    planted = {
        "ledgerproof/ingestion/capture/leak.py": "import ledgerproof.lineage.db\n",
        "ledgerproof/lineage/db.py": "import psycopg\n",
    }
    proc = _lint_l01(tmp_path, planted, L01_DRIVERS)
    _assert_broken(proc, "ledgerproof.lineage.db -> psycopg")


def test_l01_driver_isolation_passes_the_allowed_imports(tmp_path: Path) -> None:
    planted = {
        "ledgerproof/ingestion/connectors/postgres.py": "import psycopg\nimport oracledb\n",
        "ledgerproof/ingestion/connectors/sql/deep.py": "from psycopg import rows\n",
        "ledgerproof/ingestion/store/metadata.py": "import psycopg\n",
        "ledgerproof/ingestion/store/objects.py": "import boto3\nimport botocore.config\n",
        "ledgerproof/ingestion/store/aws/deep.py": "import boto3\n",
        # reaching a driver through the module that owns it is the intended route
        "ledgerproof/ingestion/capture/ok.py": "import ledgerproof.ingestion.store.objects\n",
    }
    proc = _lint_l01(tmp_path, planted, L01_DRIVERS)
    assert proc.returncode == 0, proc.stdout + proc.stderr


@pytest.mark.parametrize(
    "imported",
    [
        "ledgerproof.ingestion.store",
        "ledgerproof.ingestion.connectors",
        "ledgerproof.ingestion.capture.seal",  # added by a later task
        "ledgerproof.ingestion.types",
        "ledgerproof.testing",
        "ledgerproof.lineage",
        "ledgerproof.workflows",
    ],
)
def test_l01_verify_standalone_bites(tmp_path: Path, imported: str) -> None:
    planted = {"ledgerproof/ingestion/proof/leak.py": f"import {imported}\n"}
    if imported.endswith((".seal", ".types")):  # plain modules, not packages of the tree
        planted[imported.replace(".", "/") + ".py"] = ""
    proc = _lint_l01(tmp_path, planted, L01_VERIFY)
    _assert_broken(proc, f"ledgerproof.ingestion.proof.leak -> {imported}")


def test_l01_verify_standalone_passes_core_and_its_own_modules(tmp_path: Path) -> None:
    planted = {
        "ledgerproof/ingestion/proof/merkle.py": "import hashlib\nimport ledgerproof.core\n",
        "ledgerproof/ingestion/proof/cli.py": "from ledgerproof.ingestion.proof import merkle\n",
    }
    proc = _lint_l01(tmp_path, planted, L01_VERIFY)
    assert proc.returncode == 0, proc.stdout + proc.stderr


MODEL_SDKS = (
    "anthropic",
    "openai",
    "google",
    "vertexai",
    "mistralai",
    "cohere",
    "ollama",
    "litellm",
    "langchain",
    "langchain_core",
    "langchain_openai",
    "langchain_anthropic",
    "langgraph",
    "transformers",
    "llama_cpp",
    "vllm",
    "claude_agent_sdk",
)


@pytest.mark.parametrize("sdk", MODEL_SDKS)
def test_l01_no_llm_forbids_every_model_sdk(sdk: str) -> None:
    assert sdk in _real_config()[L01_NO_LLM]["forbidden_modules"].split()


@pytest.mark.parametrize(
    ("module", "sdk"),
    [
        ("ingestion.activities", "anthropic"),
        ("ingestion.capture.leak", "openai"),
        ("ingestion.proof.leak", "langgraph"),
        ("ingestion.store.leak", "litellm"),
    ],
)
def test_l01_no_llm_bites(tmp_path: Path, module: str, sdk: str) -> None:
    rel = "ledgerproof/" + module.replace(".", "/") + ".py"
    proc = _lint_l01(tmp_path, {rel: f"import {sdk}\n"}, L01_NO_LLM)
    _assert_broken(proc, f"ledgerproof.{module} -> {sdk}")


def test_l01_no_llm_bites_on_the_google_namespace(tmp_path: Path) -> None:
    planted = {"ledgerproof/ingestion/capture/leak.py": "import google.generativeai\n"}
    proc = _lint_l01(tmp_path, planted, L01_NO_LLM)
    _assert_broken(proc, "ledgerproof.ingestion.capture.leak -> google")


WORKFLOWS = "importlinter:contract:workflows-deterministic"


@pytest.mark.parametrize(
    "imported",
    ["ledgerproof.ingestion", "ledgerproof.lineage", "psycopg", "boto3", "duckdb", "socket"],
)
def test_workflows_deterministic_bites(tmp_path: Path, imported: str) -> None:
    planted = {"ledgerproof/workflows/leak.py": f"import {imported}\n"}
    proc = _lint_l01(tmp_path, planted, WORKFLOWS)
    _assert_broken(proc, f"ledgerproof.workflows.leak -> {imported}")


def test_workflows_deterministic_follows_indirect_imports(tmp_path: Path) -> None:
    planted = {
        "ledgerproof/workflows/leak.py": "import ledgerproof.core.db\n",
        "ledgerproof/core/db.py": "import psycopg\n",
    }
    proc = _lint_l01(tmp_path, planted, WORKFLOWS)
    _assert_broken(proc, "ledgerproof.core.db -> psycopg")


def test_workflows_deterministic_passes_temporalio_and_core(tmp_path: Path) -> None:
    planted = {
        "ledgerproof/workflows/ok.py": "import temporalio.workflow\nimport ledgerproof.core\n"
    }
    proc = _lint_l01(tmp_path, planted, WORKFLOWS)
    assert proc.returncode == 0, proc.stdout + proc.stderr
