"""tools.check_compose: the local-stack policy, rule by rule."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools import check_compose, dev_env

ROOT = Path(__file__).resolve().parents[2]
DIGEST = "@sha256:" + "a" * 64
KNOWN = frozenset({"DB_PASSWORD", "USER"})


def baseline() -> dict[str, Any]:
    return {
        "services": {
            "db": {
                "image": "postgres:16" + DIGEST,
                "restart": "unless-stopped",
                "environment": {"POSTGRES_PASSWORD": "${DB_PASSWORD:?run make up}"},
                "ports": ["127.0.0.1:${LP_DB_PORT:-5432}:5432"],
                "healthcheck": {"test": ["CMD", "pg_isready"]},
            },
            "init": {
                "image": "tools:1" + DIGEST,
                "restart": "no",
                "labels": {"ledgerproof.oneshot": "true"},
                "environment": ["URL=postgres://${USER:?x}:${DB_PASSWORD:?x}@db/app"],
            },
        }
    }


def violations(compose: dict[str, Any], tmp_path: Path) -> list[str]:
    return check_compose.check(compose, base_dir=tmp_path, known_vars=KNOWN)


def test_baseline_is_clean(tmp_path: Path) -> None:
    assert violations(baseline(), tmp_path) == []


def test_check_compose_rejects_tag_only(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["db"]["image"] = "postgres:16"
    assert violations(compose, tmp_path) == ["db: image 'postgres:16' is not pinned by digest"]


def test_check_compose_rejects_missing_healthcheck(tmp_path: Path) -> None:
    compose = baseline()
    del compose["services"]["db"]["healthcheck"]
    assert violations(compose, tmp_path) == ["db: long-running service has no healthcheck"]


def test_check_compose_rejects_disabled_healthcheck(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["db"]["healthcheck"] = {"disable": True}
    assert violations(compose, tmp_path) == ["db: long-running service has no healthcheck"]


def test_oneshot_must_not_restart(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["init"]["restart"] = "on-failure"
    assert violations(compose, tmp_path) == ['init: one-shot service must set restart: "no"']


@pytest.mark.parametrize(
    "port",
    [
        "5432:5432",
        "0.0.0.0:5432:5432",
        "5432",
        {"target": 5432, "published": 5432},
        {"target": 5432, "published": 5432, "host_ip": "0.0.0.0"},  # noqa: S104 -- rejected input
    ],
)
def test_check_compose_rejects_public_port(tmp_path: Path, port: object) -> None:
    compose = baseline()
    compose["services"]["db"]["ports"] = [port]
    [message] = violations(compose, tmp_path)
    assert message.startswith("db: port")
    assert "127.0.0.1" in message


def test_long_syntax_loopback_port_is_accepted(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["db"]["ports"] = [
        {"target": 5432, "published": 5432, "host_ip": "127.0.0.1"}
    ]
    assert violations(compose, tmp_path) == []


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("POSTGRES_PASSWORD", "hunter2"),
        ("POSTGRES_PASSWORD", "${LP_DB_PASSWORD:-hunter2}"),
        ("REDIS_AUTH", "pw-${DB_PASSWORD:?x}"),
        ("NEXTAUTH_SECRET", ""),
        ("API_TOKEN", "abc"),
    ],
)
def test_check_compose_rejects_literal_secret(tmp_path: Path, key: str, value: str) -> None:
    compose = baseline()
    compose["services"]["db"]["environment"] = {key: value}
    assert violations(compose, tmp_path) == [
        f"db: secret-like variable {key} must be exactly one ${{VAR:?}} reference"
    ]


@pytest.mark.parametrize("flag", ["true", "false", "TRUE", True, False])
def test_boolean_switch_with_a_secret_like_name_is_not_a_secret(
    tmp_path: Path, flag: object
) -> None:
    # TEMPORAL_ALLOW_NO_AUTH matches the AUTH pattern but a boolean cannot be a credential.
    compose = baseline()
    compose["services"]["db"]["environment"] = {"TEMPORAL_ALLOW_NO_AUTH": flag}
    assert violations(compose, tmp_path) == []


@pytest.mark.parametrize("value", ["yes", "1", "true-ish", "truefalse"])
def test_only_exact_booleans_are_exempt(tmp_path: Path, value: str) -> None:
    compose = baseline()
    compose["services"]["db"]["environment"] = {"REDIS_AUTH": value}
    assert violations(compose, tmp_path) == [
        "db: secret-like variable REDIS_AUTH must be exactly one ${VAR:?} reference"
    ]


def test_check_compose_rejects_literal_password_in_url(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["init"]["environment"] = ["URL=postgres://app:hunter2@db/app"]
    assert violations(compose, tmp_path) == ["init: credentials in URL must be ${VAR:?} references"]


def test_url_credentials_are_checked_even_when_ref_messages_contain_spaces(
    tmp_path: Path,
) -> None:
    compose = baseline()
    good = "http://${USER:?run make up}:${DB_PASSWORD:?run make up}@minio:9000"
    compose["services"]["init"]["environment"] = {"MC_HOST_local": good}
    assert violations(compose, tmp_path) == []
    compose["services"]["init"]["environment"] = {
        "MC_HOST_local": "http://${USER:?run make up}:hunter2@minio:9000"
    }
    assert violations(compose, tmp_path) == [
        "init: credentials in MC_HOST_local must be ${VAR:?} references"
    ]


def test_required_vars_must_be_generated_and_defaults_only_for_overrides(
    tmp_path: Path,
) -> None:
    compose = baseline()
    compose["services"]["db"]["environment"]["EXTRA"] = "${NOT_GENERATED:?x}"
    compose["services"]["db"]["environment"]["MODE"] = "${MODE:-fast}"
    assert sorted(violations(compose, tmp_path)) == [
        "compose: ${MODE:-...} has a default; only LP_* host overrides may",
        "compose: ${NOT_GENERATED} is required but tools/dev_env.py does not generate it",
    ]


def test_check_compose_rejects_unpinned_from(tmp_path: Path) -> None:
    context = tmp_path / "otel"
    context.mkdir()
    (context / "Dockerfile").write_text(
        f"FROM busybox:1{DIGEST} AS probe\n"
        "FROM --platform=linux/amd64 otel/collector:1 AS final\n"
        "COPY --from=probe /bin/busybox /probe/busybox\n",
        encoding="utf-8",
    )
    compose = baseline()
    compose["services"]["otel"] = {
        "build": {"context": "./otel"},
        "image": "local/otel:dev",
        "restart": "unless-stopped",
        "healthcheck": {"test": ["CMD", "/probe/busybox", "true"]},
    }
    assert violations(compose, tmp_path) == [
        "otel: Dockerfile FROM 'otel/collector:1' is not pinned by digest"
    ]


def test_build_string_context_and_stage_references(tmp_path: Path) -> None:
    context = tmp_path / "svc"
    context.mkdir()
    (context / "Custom.Dockerfile").write_text(
        f"FROM alpine:3{DIGEST} AS base\nFROM base\n", encoding="utf-8"
    )
    compose = baseline()
    compose["services"]["svc"] = {
        "build": {"context": "svc", "dockerfile": "Custom.Dockerfile"},
        "restart": "unless-stopped",
        "healthcheck": {"test": ["CMD", "true"]},
    }
    assert violations(compose, tmp_path) == []
    compose["services"]["svc"]["build"] = "svc"
    assert violations(compose, tmp_path) == [
        f"svc: Dockerfile {(context / 'Dockerfile').as_posix()} not found"
    ]


def test_service_without_image_or_build(tmp_path: Path) -> None:
    compose = baseline()
    compose["services"]["ghost"] = {"restart": "no", "labels": ["ledgerproof.oneshot=true"]}
    assert violations(compose, tmp_path) == ["ghost: neither image nor build is set"]


def test_load_compose_rejects_non_mapping(tmp_path: Path) -> None:
    path = tmp_path / "compose.yml"
    path.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(TypeError, match="not a compose mapping"):
        check_compose.load_compose(path)


def test_is_oneshot_accepts_both_label_syntaxes() -> None:
    assert check_compose.is_oneshot({"labels": {"ledgerproof.oneshot": "true"}})
    assert check_compose.is_oneshot({"labels": ["ledgerproof.oneshot=true"]})
    assert not check_compose.is_oneshot({"labels": ["other=true"]})
    assert not check_compose.is_oneshot({})


def test_check_compose_accepts_repo_compose() -> None:
    path = ROOT / check_compose.COMPOSE_FILE
    compose = check_compose.load_compose(path)
    assert (
        check_compose.check(
            compose, base_dir=path.parent, known_vars=frozenset(dev_env.variable_names())
        )
        == []
    )


def test_repo_compose_has_the_planned_services() -> None:
    compose = check_compose.load_compose(ROOT / check_compose.COMPOSE_FILE)
    assert set(compose["services"]) == {
        "postgres",
        "temporal-schema",
        "temporal",
        "temporal-namespace",
        "temporal-ui",
        "minio",
        "minio-init",
        "clickhouse",
        "redis",
        "langfuse-worker",
        "langfuse-web",
        "otel-collector",
    }
    oneshots = {n for n, s in compose["services"].items() if check_compose.is_oneshot(s)}
    assert oneshots == {"temporal-schema", "temporal-namespace", "minio-init"}


def test_pinned_images_lists_every_image_and_from_line() -> None:
    images = check_compose.pinned_images(ROOT / check_compose.COMPOSE_FILE)
    assert all("@sha256:" in ref for ref in images)
    assert any(ref.startswith("busybox:") for ref in images)  # from the otel Dockerfile
    assert len(images) == len(set(images))


def test_main_passes_on_repo_and_fails_on_bad_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check_compose.main([]) == 0
    assert "compose policy: OK" in capsys.readouterr().out
    path = tmp_path / "compose.yml"
    path.write_text(
        "services:\n  db:\n    image: postgres:16\n    healthcheck: {test: [CMD, 'true']}\n",
        encoding="utf-8",
    )
    assert check_compose.main(["--file", str(path)]) == 1
    assert "not pinned by digest" in capsys.readouterr().out


def test_the_l01_compose_file_holds_the_roles_one_shot_and_passes_the_policy() -> None:
    path = ROOT / "infra/compose/docker-compose.l01.yml"
    compose = check_compose.load_compose(path)
    assert check_compose.main(["--file", str(path)]) == 0
    roles = compose["services"]["ingest-roles"]
    assert check_compose.is_oneshot(roles)
    base = check_compose.load_compose(ROOT / check_compose.COMPOSE_FILE)
    assert roles["image"] == base["services"]["postgres"]["image"]


def test_the_source_database_one_shot_uses_the_pinned_postgres_image() -> None:
    compose = check_compose.load_compose(ROOT / "infra/compose/docker-compose.l01.yml")
    init = compose["services"]["sim-bank-init"]
    base = check_compose.load_compose(ROOT / check_compose.COMPOSE_FILE)
    assert check_compose.is_oneshot(init)
    assert init["image"] == base["services"]["postgres"]["image"]


def test_the_l01_bucket_one_shot_uses_the_pinned_minio_image() -> None:
    compose = check_compose.load_compose(ROOT / "infra/compose/docker-compose.l01.yml")
    init = compose["services"]["minio-l01-init"]
    base = check_compose.load_compose(ROOT / check_compose.COMPOSE_FILE)
    assert check_compose.is_oneshot(init)
    assert init["image"] == base["services"]["minio"]["image"]


def test_the_application_s3_policy_allows_no_delete_and_no_bypass() -> None:
    path = ROOT / "infra/compose/minio/lpi-app-policy.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    buckets = [
        f"arn:aws:s3:::ledgerproof-{name}" for name in ("raw", "published", "proofs", "l01-test")
    ]
    # Exactly these statements: no wildcard resource, no Condition, NotAction or NotResource.
    assert policy == {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:ListBucket", "s3:GetBucketObjectLockConfiguration"],
                "Resource": buckets,
            },
            {
                "Effect": "Allow",
                "Action": [
                    "s3:PutObject",
                    "s3:GetObject",
                    "s3:GetObjectVersion",
                    "s3:PutObjectRetention",
                ],
                "Resource": [f"{bucket}/*" for bucket in buckets],
            },
        ],
    }
