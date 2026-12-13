"""tools.terraform and the L00 module skeletons: interface only, validated, never applied."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from tools import terraform

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / terraform.MODULES_DIR
EXPECTED = ["k8s", "kms", "network", "object-store", "postgres"]
_FORBIDDEN = re.compile(
    r'^\s*(resource|data|provider|module)\s+"|^\s*required_providers\s*\{|^\s*backend\s+"',
    re.MULTILINE,
)
_VARIABLE = re.compile(r'^variable\s+"(?P<name>[a-z_]+)"\s+\{', re.MULTILINE)


def test_tools_terraform_module_discovery() -> None:
    assert terraform.modules(ROOT) == EXPECTED


def test_module_discovery_refuses_an_empty_tree(tmp_path: Path) -> None:
    (tmp_path / terraform.MODULES_DIR).mkdir(parents=True)
    with pytest.raises(ValueError, match="no terraform modules"):
        terraform.modules(tmp_path)


@pytest.mark.parametrize("module", EXPECTED)
def test_module_is_an_interface_only_skeleton(module: str) -> None:
    directory = MODULES / module
    for name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "README.md"):
        assert (directory / name).is_file(), f"{module}/{name} is missing"
    assert list((directory / "tests").glob("*.tftest.hcl")), f"{module} has no terraform tests"
    for tf in directory.glob("*.tf"):
        text = tf.read_text(encoding="utf-8")
        assert not _FORBIDDEN.search(text), f"{module}/{tf.name}: L00 modules declare no infra"
    assert 'required_version = ">= 1.9"' in (directory / "versions.tf").read_text("utf-8")
    assert "Owner:" in (directory / "main.tf").read_text("utf-8")


def _variable_blocks(text: str) -> dict[str, str]:
    # Brace matching is enough here: the only braces inside strings are balanced regex
    # quantifiers such as {2,30}.
    blocks: dict[str, str] = {}
    for match in _VARIABLE.finditer(text):
        start, depth = match.end() - 1, 0
        for index in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[index], 0)
            if depth == 0:
                blocks[match["name"]] = text[start + 1 : index]
                break
    return blocks


@pytest.mark.parametrize("module", EXPECTED)
def test_every_variable_is_typed_described_and_documented(module: str) -> None:
    blocks = _variable_blocks((MODULES / module / "variables.tf").read_text(encoding="utf-8"))
    assert blocks, f"{module} declares no variables"
    readme = (MODULES / module / "README.md").read_text(encoding="utf-8")
    for name, body in blocks.items():
        assert re.search(r"^\s+type\s+=", body, re.MULTILINE), f"{module}.{name} has no type"
        assert re.search(r"^\s+description\s+=", body, re.MULTILINE), f"{module}.{name}"
        assert f"`{name}`" in readme, f"{module}/README.md does not document {name}"


def test_plan_variables_are_declared() -> None:
    # The variable set the L00 plan (Task 8) fixes for each module.
    expected = {
        "network": {"name", "cidr_block", "availability_zones", "tags"},
        "postgres": {
            "engine_version",
            "instance_class",
            "storage_gb",
            "multi_az",
            "backup_retention_days",
            "kms_key_id",
        },
        "object-store": {
            "buckets",
            "versioning",
            "object_lock_enabled",
            "retention_days",
            "kms_key_id",
        },
        "k8s": {"cluster_version", "node_pools"},
        "kms": {"data_key_alias", "audit_anchor_signing_key_spec", "rotation_enabled"},
    }
    for module, names in expected.items():
        text = (MODULES / module / "variables.tf").read_text(encoding="utf-8")
        assert set(_variable_blocks(text)) == names, module


def test_docker_argv_is_pinned_offline_and_readonly() -> None:
    argv = terraform.docker_argv(MODULES / "kms")
    assert argv[:3] == ["docker", "run", "--rm"]
    assert "--network=none" in argv
    assert terraform.IMAGE.startswith("hashicorp/terraform:1.")
    assert "@sha256:" in terraform.IMAGE
    mounts = [argv[i + 1] for i, a in enumerate(argv) if a == "-v"]
    assert mounts == [f"{MODULES / 'kms'}:/module:ro"]
    script = argv[-1]
    steps = [s.strip() for s in script.split(";")]
    assert steps[0] == "set -e"
    assert [s.split()[1] for s in steps[1:]] == ["fmt", "init", "validate", "test"]
    assert "-backend=false" in script
    assert "-check" in script


def test_main_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert terraform.main(["apply"]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_refuses_an_empty_tree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert terraform.main(["validate"], root=tmp_path) == 2
    assert "no terraform modules" in capsys.readouterr().err


def _copy_module(tmp_path: Path, module: str) -> tuple[Path, Path]:
    root = tmp_path / "a b&c"
    target = root / terraform.MODULES_DIR / module
    shutil.copytree(MODULES / module, target)
    return root, target


@pytest.mark.docker
def test_validate_passes_on_the_repo_modules(capfd: pytest.CaptureFixture[str]) -> None:
    assert terraform.main(["validate"]) == 0
    out = capfd.readouterr().out
    assert out.count("Success! The configuration is valid.") == len(EXPECTED)
    assert "terraform: 5 modules OK" in out


@pytest.mark.docker
def test_validate_fails_when_a_validation_is_loosened(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    # Mutation check: if the CIDR rule accepted anything, the module's own tests must fail.
    root, module = _copy_module(tmp_path, "network")
    variables = module / "variables.tf"
    text = variables.read_text(encoding="utf-8")
    # A validation must reference its variable, so "accept anything" is can(var.x).
    loosened = re.sub(
        r"condition\s+= can\(cidrhost[^\n]+", "condition     = can(var.cidr_block)", text
    )
    assert loosened != text
    variables.write_text(loosened, encoding="utf-8")
    assert terraform.main(["validate"], root=root) == 1
    captured = capfd.readouterr()
    # The first run that relies on the CIDR rule fails; terraform skips the runs after it.
    assert 'run "rejects_bad_name"... pass' in captured.out
    assert 'run "rejects_prefix_outside_16_to_24"... fail' in captured.out
    assert "var.cidr_block, was expected to report an error but did" in captured.err
    assert "terraform: FAILED: network" in captured.err


@pytest.mark.docker
def test_validate_fails_on_unformatted_code(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    root, module = _copy_module(tmp_path, "kms")
    main_tf = module / "main.tf"
    main_tf.write_text(main_tf.read_text(encoding="utf-8") + "locals {\nx=1\n}\n", "utf-8")
    assert terraform.main(["validate"], root=root) == 1
    assert "terraform: FAILED: kms" in capfd.readouterr().err
