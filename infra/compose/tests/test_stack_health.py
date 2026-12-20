"""Integration: the running local stack (``make up``) does what ADR-0004 promises.

Stdlib and ``docker compose exec`` only: no database driver is a test dependency. If the
stack is down these tests FAIL (never skip) with an instruction to run ``make up``.
"""

from __future__ import annotations

import json
import subprocess
import urllib.request
from pathlib import Path

import pytest

from tools import check_compose, stack

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[3]
COMPOSE = check_compose.load_compose(ROOT / check_compose.COMPOSE_FILE)
SERVICES = tuple(COMPOSE["services"])
ONESHOTS = tuple(n for n, s in COMPOSE["services"].items() if check_compose.is_oneshot(s))


def compose(*args: str) -> str:
    result = subprocess.run(
        stack.compose_argv(ROOT, *args),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert result.returncode == 0, f"docker compose {' '.join(args)} failed: {result.stderr}"
    return result.stdout.strip()


def psql(database: str, sql: str) -> str:
    return compose("exec", "-T", "postgres", "psql", "-U", "postgres", "-d", database, "-tAc", sql)


def mc_stat(target: str) -> str:
    return compose("exec", "-T", "minio", "mc", "stat", "--json", target)


def published(service: str, port: int) -> str:
    return "http://" + compose("port", service, str(port))


@pytest.fixture(scope="module", autouse=True)
def running_stack() -> None:
    states = stack.parse_ps(compose("ps", "--all", "--format", "json"))
    if not states:
        pytest.fail("the local stack is not running: run `make pull` then `make up`")


def test_every_service_is_healthy_and_every_oneshot_succeeded() -> None:
    states = stack.parse_ps(compose("ps", "--all", "--format", "json"))
    verdict = stack.evaluate(states, services=SERVICES, oneshots=ONESHOTS)
    assert verdict.failed == {}
    assert verdict.pending == {}


def test_pgvector_is_installed_in_the_ledgerproof_database() -> None:
    assert psql("ledgerproof", "SELECT extversion FROM pg_extension WHERE extname='vector'") == (
        "0.8.7"
    )


def test_each_consumer_owns_only_its_databases() -> None:
    owners = psql(
        "postgres",
        "SELECT string_agg(datname || '=' || pg_get_userbyid(datdba), ',' ORDER BY datname) "
        "FROM pg_database WHERE datname IN "
        "('ledgerproof','langfuse','temporal','temporal_visibility')",
    )
    assert owners == (
        "langfuse=langfuse,ledgerproof=ledgerproof,temporal=temporal,temporal_visibility=temporal"
    )
    assert psql("postgres", "SELECT rolsuper FROM pg_roles WHERE rolname='ledgerproof'") == "f"


def test_temporal_default_namespace_is_registered() -> None:
    body = compose(
        "exec", "-T", "temporal", "wget", "-qO-", "http://127.0.0.1:7243/api/v1/namespaces/default"
    )
    info = json.loads(body)["namespaceInfo"]
    assert info["name"] == "default"
    assert info["state"] == "NAMESPACE_STATE_REGISTERED"


def test_raw_bucket_has_object_lock_and_versioning() -> None:
    raw = json.loads(mc_stat("local/ledgerproof-raw"))
    assert raw["ObjectLock"]["enabled"] == "Enabled"
    assert raw["Versioning"]["status"] == "Enabled"
    assert json.loads(mc_stat("local/langfuse"))["status"] == "success"


def test_langfuse_health_endpoint_returns_200() -> None:
    url = published("langfuse-web", 3000) + "/api/public/health"
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 (loopback http)
        assert response.status == 200


def test_otlp_http_accepts_an_empty_trace_export() -> None:
    request = urllib.request.Request(  # noqa: S310 (loopback http)
        published("otel-collector", 4318) + "/v1/traces",
        data=b'{"resourceSpans":[]}',
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310
        assert response.status == 200


def test_every_published_port_is_loopback_only() -> None:
    rows = [json.loads(line) for line in compose("ps", "--format", "json").splitlines()]
    published_ips = {
        p["URL"] for r in rows for p in (r.get("Publishers") or []) if p.get("PublishedPort")
    }
    assert published_ips == {"127.0.0.1"}
