"""``lp-chaos generate`` and ``run.json`` (plan Task 14, amendment A3).

``run.json`` carries hashes, configs and the seed only: no label, no timestamp, no
absolute path, so one ``(seed, rows, config)`` gives the same bytes on every machine.
"""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.testing.chaos_generator.cli import main
from ledgerproof.testing.chaos_generator.config import (
    config_fingerprint,
    load_generator_config,
)
from ledgerproof.testing.chaos_generator.run_record import run_record
from ledgerproof.testing.chaos_generator.treehash import tree_sha256

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = ROOT / "config" / "generator" / "default.v1.yaml"
TOLERANCES = ROOT / "config" / "recon" / "tolerances.v1.yaml"
ROWS = "2500"


@pytest.fixture(scope="module")
def small_config(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The default config with small batches and an even currency mix, so 2,500 rows hold
    every sub-type."""
    data = load_generator_config(DEFAULT_CONFIG).model_dump(mode="json")
    data.update(
        min_per_subtype=2,
        batch_size_buckets=[[50, 90, 1]],
        currency_mix_bps={"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500},
    )
    path = tmp_path_factory.mktemp("config") / "small.v1.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def run(config: Path, out: Path, *extra: str) -> int:
    return main(
        [
            "generate",
            "--seed",
            "4",
            "--rows",
            ROWS,
            "--config",
            str(config),
            "--out",
            str(out),
            "--workers",
            "1",
            *extra,
        ]
    )


@pytest.fixture(scope="module")
def dataset(small_config: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("cli") / "data set & more"
    assert run(small_config, out) == 0
    return out


# ---------------------------------------------------------------- output directory


def test_cli_refuses_nonempty_out(
    small_config: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keep = tmp_path / "keep.txt"
    keep.write_bytes(b"precious")
    with pytest.raises(SystemExit) as caught:
        run(small_config, tmp_path)
    assert caught.value.code == 64
    assert "--force" in capsys.readouterr().err
    assert keep.read_bytes() == b"precious"


def test_cli_force_never_deletes_a_directory_it_did_not_write(
    small_config: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    keep = tmp_path / "keep.txt"
    keep.write_bytes(b"precious")
    (tmp_path / "ledgers").mkdir()
    with pytest.raises(SystemExit) as caught:
        run(small_config, tmp_path, "--force")
    assert caught.value.code == 64
    assert "keep.txt" in capsys.readouterr().err
    assert keep.read_bytes() == b"precious"


def test_cli_force_replaces_an_earlier_dataset(
    small_config: Path, dataset: Path, tmp_path: Path
) -> None:
    out = tmp_path / "again"
    assert run(small_config, out, "--evidence", "none") == 0
    (out / "ledgers" / "stale.csv").write_bytes(b"left over\n")
    (out / "run.json").unlink()  # an interrupted run has no run.json yet
    assert run(small_config, out, "--force") == 0
    assert not (out / "ledgers" / "stale.csv").exists()
    assert tree_sha256(out, lambda _: True) == tree_sha256(dataset, lambda _: True)


def test_cli_default_out_is_relative_to_the_working_directory(
    small_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    args = ["generate", "--seed", "4", "--rows", ROWS, "--config", str(small_config)]
    assert main([*args, "--evidence", "none"]) == 0
    assert (tmp_path / "out" / "chaos" / f"seed-4-rows-{ROWS}" / "run.json").is_file()


# ---------------------------------------------------------------- arguments


@pytest.mark.parametrize(
    ("given", "effective"),
    [("5e-3", "0.005"), ("0.0050", "0.0050"), ("0", "0"), ("0.01", "0.01"), ("0E-7", "0.0000000")],
)
def test_cli_accepts_decimal_injection_rates(
    small_config: Path, tmp_path: Path, given: str, effective: str
) -> None:
    out = tmp_path / "out"
    assert run(small_config, out, "--evidence", "none", "--injection-rate", given) == 0
    written = yaml.safe_load((out / "run" / "generator.config.yaml").read_text("utf-8"))
    assert written["injection_rate"] == effective
    assert load_generator_config(out / "run" / "generator.config.yaml").injection_rate == Decimal(
        given
    )


@pytest.mark.parametrize("given", ["abc", "0.5%", "nan", "NaN", "inf", "-0.001", "1.5", "", "1,5"])
def test_cli_rejects_float_like_injection_rate_formats(
    small_config: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], given: str
) -> None:
    with pytest.raises(SystemExit) as caught:
        run(small_config, tmp_path / "out", "--injection-rate", given)
    assert caught.value.code == 64
    assert "--injection-rate" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "arguments",
    [
        ["generate", "--seed", "x"],
        ["generate", "--seed", "1", "--rows", "0"],
        ["generate", "--seed", "-1"],
        ["generate", "--seed", "1", "--workers", "0"],
        ["generate", "--seed", "1", "--min-per-subtype", "0"],
        ["generate", "--seed", "1", "--evidence", "some"],
        ["generate"],
        [],
    ],
)
def test_cli_usage_errors_exit_64(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(arguments)
    assert caught.value.code == 64
    assert "usage: lp-chaos" in capsys.readouterr().err


def test_cli_min_per_subtype_overrides_the_config(small_config: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert run(small_config, out, "--evidence", "none", "--min-per-subtype", "3") == 0
    assert load_generator_config(out / "run" / "generator.config.yaml").min_per_subtype == 3
    summary = json.loads((out / "manifest" / "summary.json").read_text("utf-8"))
    assert min(summary["per_subtype"].values()) >= 3


def test_cli_invalid_config_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text(DEFAULT_CONFIG.read_text("utf-8").replace('"0.005"', "0.005"), encoding="utf-8")
    assert run(bad, tmp_path / "out") == 2
    assert "injection_rate" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_cli_impossible_generation_exits_2(
    small_config: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["generate", "--seed", "4", "--rows", "60", "--config", str(small_config)]
    assert main([*args, "--out", str(tmp_path / "out")]) == 2
    assert "lp-chaos:" in capsys.readouterr().err


def test_cli_prints_elapsed_and_per_subtype_counts(
    small_config: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert run(small_config, out, "--evidence", "none") == 0
    printed = capsys.readouterr().out
    summary = json.loads((out / "manifest" / "summary.json").read_text("utf-8"))
    for subtype, count in summary["per_subtype"].items():
        assert re.search(rf"^{re.escape(subtype)}\s+{count}$", printed, re.MULTILINE)
    assert re.search(rf"^total\s+{summary['break_events']}$", printed, re.MULTILINE)
    assert re.search(r"^elapsed \d+\.\d{3} s$", printed, re.MULTILINE)
    assert re.search(rf"^rows {ROWS}, batches \d+, documents 0$", printed, re.MULTILINE)


# ---------------------------------------------------------------- run.json


def test_run_json_has_no_timestamps_and_hashes_every_file(dataset: Path) -> None:
    raw = (dataset / "run.json").read_bytes()
    record = json.loads(raw, parse_float=Decimal)
    assert raw == canonical_bytes(record) + b"\n"

    on_disk = sorted(p.relative_to(dataset).as_posix() for p in dataset.rglob("*") if p.is_file())
    assert sorted(record["files"]) == [name for name in on_disk if name != "run.json"]
    for relpath, digest in record["files"].items():
        assert hashlib.sha256((dataset / relpath).read_bytes()).hexdigest() == digest
    assert any(name.startswith("evidence/") for name in record["files"])

    tops = ("ledgers/", "reference/", "manifest/", "run/")
    assert record["dataset_sha256"] == tree_sha256(dataset, lambda rel: rel.startswith(tops))
    assert record["evidence_sha256"] == tree_sha256(
        dataset, lambda rel: rel.startswith("evidence/")
    )
    assert record["output_sha256"] == tree_sha256(dataset, lambda rel: rel != "run.json")

    text = raw.decode("utf-8")
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", text), "a timestamp"
    assert str(dataset) not in text
    assert str(dataset.as_posix()) not in text
    assert not re.search(r"[A-Za-z]:[\\/]|\"/", text), "an absolute path"
    # Amendment A3: no label information. File names (manifest/breaks.parquet) are not labels.
    without_names = canonical_bytes({**record, "files": sorted(record["files"].values())})
    assert not re.search(
        r"subtype|break|categor|delta|per_|decoy", without_names.decode(), re.IGNORECASE
    )


def test_run_json_records_seed_rows_and_configs(dataset: Path) -> None:
    record = json.loads((dataset / "run.json").read_bytes(), parse_float=Decimal)
    assert record["schema_version"] == "run.v1"
    assert (record["seed"], record["rows"], record["evidence"]) == (4, int(ROWS), True)
    assert record["generator"] == {"package": "ledgerproof-testing", "version": "0.1.0"}
    effective = config_fingerprint(dataset / "run" / "generator.config.yaml")
    tolerances = config_fingerprint(TOLERANCES)
    assert record["configs"] == {
        "generator": {"id": effective.id, "version": effective.version, "sha256": effective.sha256},
        "tolerances": {
            "id": tolerances.id,
            "version": tolerances.version,
            "sha256": tolerances.sha256,
        },
    }


def test_chaos_determinism_cli_same_seed(small_config: Path, dataset: Path, tmp_path: Path) -> None:
    again = tmp_path / "again"
    assert run(small_config, again, "--workers", "3") == 0
    assert (again / "run.json").read_bytes() == (dataset / "run.json").read_bytes()
    assert tree_sha256(again, lambda _: True) == tree_sha256(dataset, lambda _: True)
    other = tmp_path / "other"
    args = ["generate", "--seed", "5", "--rows", ROWS, "--config", str(small_config)]
    assert main([*args, "--out", str(other), "--workers", "1"]) == 0
    other_run = json.loads((other / "run.json").read_bytes(), parse_float=Decimal)
    first_run = json.loads((dataset / "run.json").read_bytes(), parse_float=Decimal)
    assert other_run["dataset_sha256"] != first_run["dataset_sha256"]


def test_run_record_refuses_to_hash_itself(dataset: Path) -> None:
    with pytest.raises(ValueError, match="cannot hash itself"):
        run_record(seed=4, rows=1, evidence=False, out=dataset, files={"run.json": "0" * 64})
