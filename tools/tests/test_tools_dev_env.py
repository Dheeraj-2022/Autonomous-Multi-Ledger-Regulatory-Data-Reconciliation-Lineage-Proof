"""tools.dev_env: the generated, gitignored compose .env file."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tools import dev_env

ROOT = Path(__file__).resolve().parents[2]


def read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key] = value
    return values


def test_dev_env_init_idempotent_complete_unique(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    first = dev_env.init(path)
    content = path.read_bytes()
    second = dev_env.init(path)

    assert path.read_bytes() == content  # idempotent, byte for byte
    assert first.created == dev_env.variable_names()
    assert first.kept == ()
    assert second.created == ()
    assert second.kept == dev_env.variable_names()

    values = read_env(path)
    assert tuple(values) == dev_env.variable_names()
    generated = [values[name] for name in dev_env.GENERATED]
    assert len(set(generated)) == len(generated)  # every secret is distinct
    assert all(re.fullmatch(r"[0-9a-f]{48}", values[n]) for n in dev_env.PASSWORD_LIKE)
    assert re.fullmatch(r"[0-9a-f]{64}", values["ENCRYPTION_KEY"])
    assert re.fullmatch(r"pk-lf-[0-9a-f]{32}", values["LANGFUSE_INIT_PROJECT_PUBLIC_KEY"])
    assert re.fullmatch(r"sk-lf-[0-9a-f]{32}", values["LANGFUSE_INIT_PROJECT_SECRET_KEY"])
    assert b"\r" not in content


def test_two_inits_generate_different_secrets(tmp_path: Path) -> None:
    dev_env.init(tmp_path / "a.env")
    dev_env.init(tmp_path / "b.env")
    a, b = read_env(tmp_path / "a.env"), read_env(tmp_path / "b.env")
    assert all(a[name] != b[name] for name in dev_env.GENERATED)


def test_init_keeps_existing_values_and_extra_overrides(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    operator_value = "chosen-by-operator"
    path.write_text(
        f"# local overrides\nPOSTGRES_PASSWORD={operator_value}\nLP_POSTGRES_PORT=6543\n",
        encoding="utf-8",
    )
    result = dev_env.init(path)
    values = read_env(path)
    assert values["POSTGRES_PASSWORD"] == operator_value
    assert values["LP_POSTGRES_PORT"] == "6543"
    assert "POSTGRES_PASSWORD" in result.kept
    assert "POSTGRES_PASSWORD" not in result.created
    assert set(dev_env.variable_names()) <= set(values)


def test_init_regenerates_empty_values(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("REDIS_PASSWORD=\n", encoding="utf-8")
    dev_env.init(path)
    assert re.fullmatch(r"[0-9a-f]{48}", read_env(path)["REDIS_PASSWORD"])


@pytest.mark.parametrize("bad", ["no equals sign\n", "lower_case=x\n", "export A=b\n"])
def test_init_refuses_malformed_files(tmp_path: Path, bad: str) -> None:
    path = tmp_path / ".env"
    path.write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        dev_env.init(path)


def test_main_reports_counts_but_never_values(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / ".env"
    assert dev_env.main(["init", "--path", str(path)]) == 0
    out = capsys.readouterr().out
    assert "generated" in out
    for value in read_env(path).values():
        assert value not in out


def test_compose_env_file_is_gitignored() -> None:
    result = subprocess.run(
        ["git", "check-ignore", "-q", "infra/compose/.env"], cwd=ROOT, check=False
    )
    assert result.returncode == 0


def test_init_adds_the_ingest_passwords_and_keeps_every_old_line(tmp_path: Path) -> None:
    """An L00 file gains the L01 keys; volumes depend on the values it already holds."""
    path = tmp_path / ".env"
    dev_env.init(path)
    added = ("INGEST_OWNER_PASSWORD", "INGEST_APP_PASSWORD")
    assert set(added) <= set(dev_env.PASSWORD_LIKE)
    old = [
        line
        for line in path.read_bytes().splitlines(keepends=True)
        if not line.startswith(tuple(f"{name}=".encode() for name in added))
    ]
    old.append(b"LP_POSTGRES_PORT=6543\n")
    path.write_bytes(b"".join(old))

    result = dev_env.init(path)

    new = path.read_bytes().splitlines(keepends=True)
    assert set(result.created) == set(added)
    assert [line for line in old if line not in new] == []
    assert len(new) == len(old) + len(added)


def test_init_adds_the_source_passwords_and_keeps_every_old_line(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    dev_env.init(path)
    added = ("SIM_OWNER_PASSWORD", "LPI_SOURCE_RO_PASSWORD")
    assert set(added) <= set(dev_env.PASSWORD_LIKE)
    old = [
        line
        for line in path.read_bytes().splitlines(keepends=True)
        if not line.startswith(tuple(f"{name}=".encode() for name in added))
    ]
    path.write_bytes(b"".join(old))

    result = dev_env.init(path)

    new = path.read_bytes().splitlines(keepends=True)
    assert set(result.created) == set(added)
    assert [line for line in old if line not in new] == []
    assert len(new) == len(old) + len(added)


def test_init_generates_the_object_store_secret_and_the_dev_kms_seed(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    dev_env.init(path)
    values = read_env(path)
    # MinIO takes a secret key of at most 40 characters; the seed is 32 bytes.
    assert re.fullmatch(r"[0-9a-f]{40}", values["LPI_S3_SECRET"])
    assert re.fullmatch(r"[0-9a-f]{64}", values["LPI_DEV_KMS_SEED"])


def test_init_adds_the_landing_secrets_and_keeps_every_old_line(tmp_path: Path) -> None:
    """Stored chunks are wrapped under the seed: an existing value must never change."""
    path = tmp_path / ".env"
    dev_env.init(path)
    added = ("LPI_S3_SECRET", "LPI_DEV_KMS_SEED")
    old = [
        line
        for line in path.read_bytes().splitlines(keepends=True)
        if not line.startswith(tuple(f"{name}=".encode() for name in added))
    ]
    path.write_bytes(b"".join(old))

    result = dev_env.init(path)
    content = path.read_bytes()

    new = content.splitlines(keepends=True)
    assert set(result.created) == set(added)
    assert [line for line in old if line not in new] == []
    assert len(new) == len(old) + len(added)
    assert dev_env.init(path).created == ()
    assert path.read_bytes() == content
