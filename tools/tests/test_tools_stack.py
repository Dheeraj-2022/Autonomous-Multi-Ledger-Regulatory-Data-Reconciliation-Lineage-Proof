"""tools.stack: compose invocation and the wait-for-healthy logic (no docker needed)."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from tools import check_compose, stack
from tools.stack import ServiceState, evaluate, parse_ps, wait_until_healthy

ROOT = Path(__file__).resolve().parents[2]
SERVICES = ("db", "web", "init")
ONESHOTS = ("init",)


def row(service: str, state: str, health: str = "", exit_code: int = 0) -> dict[str, object]:
    # The subset of `docker compose ps --format json` fields the tool reads.
    return {
        "Service": service,
        "Name": f"ledgerproof-{service}-1",
        "State": state,
        "Health": health,
        "ExitCode": exit_code,
        "Status": "irrelevant",
    }


def test_parse_ps_reads_ndjson_and_array_forms() -> None:
    rows = [row("db", "running", "healthy"), row("init", "exited", exit_code=3)]
    expected = [
        ServiceState("db", "running", "healthy", 0),
        ServiceState("init", "exited", "", 3),
    ]
    assert parse_ps("\n".join(json.dumps(r) for r in rows) + "\n") == expected
    assert parse_ps(json.dumps(rows)) == expected
    assert parse_ps("") == []
    assert parse_ps("  \n") == []


def test_stack_health_eval() -> None:
    healthy = [
        ServiceState("db", "running", "healthy", 0),
        ServiceState("web", "running", "healthy", 0),
        ServiceState("init", "exited", "", 0),
    ]
    verdict = evaluate(healthy, services=SERVICES, oneshots=ONESHOTS)
    assert verdict.ready
    assert verdict.failed == {}
    assert verdict.pending == {}

    starting = [
        ServiceState("db", "running", "starting", 0),
        ServiceState("init", "running", "", 0),
    ]
    verdict = evaluate(starting, services=SERVICES, oneshots=ONESHOTS)
    assert not verdict.ready
    assert verdict.failed == {}
    assert verdict.pending == {
        "db": "running (starting)",
        "web": "not created yet",
        "init": "one-shot still running",
    }

    broken = [
        ServiceState("db", "running", "unhealthy", 0),
        ServiceState("web", "exited", "", 137),
        ServiceState("init", "exited", "", 1),
    ]
    verdict = evaluate(broken, services=SERVICES, oneshots=ONESHOTS)
    assert not verdict.ready
    assert verdict.failed == {
        "db": "unhealthy",
        "web": "exited with code 137",
        "init": "one-shot exited with code 1",
    }


def test_long_running_service_without_health_status_is_pending() -> None:
    verdict = evaluate([ServiceState("db", "running", "", 0)], services=("db",), oneshots=())
    assert verdict.pending == {"db": "running (no health status yet)"}


class FakeTime:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def probes(*snapshots: Sequence[ServiceState]) -> Iterator[Sequence[ServiceState]]:
    yield from snapshots
    while True:
        yield snapshots[-1]


def test_wait_until_healthy_reports_elapsed_time() -> None:
    clock = FakeTime()
    snapshots = probes(
        [ServiceState("db", "running", "starting", 0)],
        [ServiceState("db", "running", "starting", 0)],
        [ServiceState("db", "running", "healthy", 0)],
    )
    verdict, elapsed = wait_until_healthy(
        lambda: next(snapshots),
        services=("db",),
        oneshots=(),
        timeout_s=60,
        interval_s=2,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert verdict.ready
    assert elapsed == 4
    assert clock.sleeps == [2, 2]


def test_wait_until_healthy_times_out() -> None:
    clock = FakeTime()
    snapshots = probes([ServiceState("db", "running", "starting", 0)])
    verdict, elapsed = wait_until_healthy(
        lambda: next(snapshots),
        services=("db",),
        oneshots=(),
        timeout_s=10,
        interval_s=3,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert not verdict.ready
    assert verdict.pending == {"db": "running (starting)"}
    assert elapsed >= 10


def test_wait_until_healthy_fails_fast() -> None:
    clock = FakeTime()
    snapshots = probes([ServiceState("db", "exited", "", 1)])
    verdict, elapsed = wait_until_healthy(
        lambda: next(snapshots),
        services=("db",),
        oneshots=(),
        timeout_s=180,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert verdict.failed == {"db": "exited with code 1"}
    assert elapsed == 0
    assert clock.sleeps == []


def test_compose_argv_pins_project_file_and_env(tmp_path: Path) -> None:
    argv = stack.compose_argv(tmp_path, "ps", "-a")
    assert argv[:2] == ["docker", "compose"]
    assert argv[argv.index("-f") + 1] == str(tmp_path / "infra" / "compose" / "docker-compose.yml")
    assert argv[argv.index("--env-file") + 1] == str(tmp_path / "infra" / "compose" / ".env")
    assert argv[argv.index("--project-directory") + 1] == str(tmp_path / "infra" / "compose")
    assert argv[-2:] == ["ps", "-a"]


class FakeDocker:
    """Records docker invocations and answers `ps` with a fixed healthy stack."""

    def __init__(
        self, *, fail_on: str | None = None, ps_rows: list[dict[str, object]] | None = None
    ) -> None:
        self.calls: list[list[str]] = []
        self.fail_on = fail_on
        self.ps_rows = ps_rows or [row("db", "running", "healthy"), row("init", "exited")]

    def __call__(self, argv: list[str], *, capture: bool) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if self.fail_on is not None and self.fail_on in argv:
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        if "ps" in argv:
            out = "\n".join(map(json.dumps, self.ps_rows))
            return subprocess.CompletedProcess(argv, 0, out, "")
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def mini_root(tmp_path: Path) -> Path:
    compose_dir = tmp_path / "infra" / "compose"
    compose_dir.mkdir(parents=True)
    (compose_dir / "docker-compose.yml").write_text(
        "services:\n"
        "  db:\n    image: x\n"
        "  init:\n    image: y\n    restart: 'no'\n"
        "    labels: {ledgerproof.oneshot: 'true'}\n",
        encoding="utf-8",
    )
    return tmp_path


def subcommands(fake: FakeDocker) -> list[list[str]]:
    return [call[call.index("--env-file") + 2 :] for call in fake.calls]


def test_main_up_generates_env_starts_and_waits(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeDocker()
    assert stack.main(["up", "--timeout", "30"], root=mini_root, runner=fake) == 0
    assert (mini_root / "infra" / "compose" / ".env").is_file()
    assert subcommands(fake)[0] == ["up", "--detach", "--pull", "never", "--no-build"]
    assert ["ps", "--all", "--format", "json"] in subcommands(fake)
    assert "stack healthy in" in capsys.readouterr().out


def test_main_up_counts_time_spent_inside_compose_up(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeTime()
    fake = FakeDocker()

    def slow_up(argv: list[str], *, capture: bool) -> subprocess.CompletedProcess[str]:
        if "up" in argv:
            clock.now += 60  # `compose up -d` blocks while depends_on conditions settle
        return fake(argv, capture=capture)

    code = stack.main(
        ["up"], root=mini_root, runner=slow_up, monotonic=clock.monotonic, sleep=clock.sleep
    )
    assert code == 0
    assert "stack healthy in 60.0s" in capsys.readouterr().out


def test_main_up_points_at_make_pull_when_images_are_missing(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeDocker(fail_on="up")
    assert stack.main(["up"], root=mini_root, runner=fake) == 1
    assert "make pull" in capsys.readouterr().err


def test_main_up_failure_reports_the_unhealthy_dependency(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeDocker(fail_on="up", ps_rows=[row("db", "running", "unhealthy")])
    assert stack.main(["up"], root=mini_root, runner=fake) == 1
    err = capsys.readouterr().err
    assert "db: unhealthy" in err
    assert "init: not created yet" in err
    assert ["logs", "--no-color", "--tail", "50", "db"] in subcommands(fake)


def test_main_up_timeout_prints_logs_of_unready_services(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeDocker(ps_rows=[row("db", "running", "starting")])
    clock = FakeTime()
    code = stack.main(
        ["up", "--timeout", "5"],
        root=mini_root,
        runner=fake,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert code == 1
    assert sum(clock.sleeps) >= 5  # it really waited out the budget, on the fake clock
    err = capsys.readouterr().err
    assert "not healthy after" in err
    assert "db: running (starting)" in err
    assert ["logs", "--no-color", "--tail", "50", "db"] in subcommands(fake)


def test_main_pull_and_down(mini_root: Path) -> None:
    fake = FakeDocker()
    assert stack.main(["pull"], root=mini_root, runner=fake) == 0
    assert subcommands(fake) == [["pull", "--ignore-buildable"], ["build", "--pull"]]

    fake = FakeDocker()
    assert stack.main(["down", "--volumes"], root=mini_root, runner=fake) == 0
    assert subcommands(fake) == [["down", "--remove-orphans", "--volumes"]]


BASE_A = "busybox:1.38.0-musl@sha256:" + "a" * 64
BASE_B = "otel/collector:0.1.0@sha256:" + "b" * 64


@pytest.fixture
def build_root(mini_root: Path) -> Path:
    """mini_root plus a buildable service whose Dockerfile has two external FROMs."""
    compose_dir = mini_root / "infra" / "compose"
    with (compose_dir / "docker-compose.yml").open("a", encoding="utf-8") as compose:
        compose.write("  otel:\n    build: ./otel\n")
    (compose_dir / "otel").mkdir()
    (compose_dir / "otel" / "Dockerfile").write_text(
        f"FROM {BASE_A} AS probe\nFROM {BASE_B}\nCOPY --from=probe /bin/busybox /probe/busybox\n",
        encoding="utf-8",
    )
    return mini_root


def test_main_pull_puts_every_build_base_in_the_image_store(build_root: Path) -> None:
    """CI regression (2026-12-20): `compose build --pull` leaves Dockerfile bases in
    BuildKit's cache only, so gate step 0 found them missing. Pull each one explicitly."""
    fake = FakeDocker()
    assert stack.main(["pull"], root=build_root, runner=fake) == 0
    compose_pull, base_a, base_b, compose_build = fake.calls
    assert compose_pull[-2:] == ["pull", "--ignore-buildable"]
    assert base_a == ["docker", "pull", BASE_A]
    assert base_b == ["docker", "pull", BASE_B]
    assert compose_build[-2:] == ["build", "--pull"]


def test_main_pull_stops_when_a_base_pull_fails(build_root: Path) -> None:
    fake = FakeDocker(fail_on=BASE_A)
    assert stack.main(["pull"], root=build_root, runner=fake) == 1
    assert fake.calls[-1] == ["docker", "pull", BASE_A]


def test_build_bases_of_the_real_stack_are_pinned_and_checked_by_the_gate() -> None:
    compose = stack.ROOT / "infra" / "compose" / "docker-compose.yml"
    bases = check_compose.build_bases(compose)
    assert bases, "the stack builds no image: the regression test would be vacuous"
    assert all("@sha256:" in ref for ref in bases)
    assert set(bases) <= set(check_compose.pinned_images(compose))


def test_main_pull_stops_at_first_failure(mini_root: Path) -> None:
    fake = FakeDocker(fail_on="pull")
    assert stack.main(["pull"], root=mini_root, runner=fake) == 1
    assert len(fake.calls) == 1


def test_default_runner_runs_a_real_process() -> None:
    git = shutil.which("git")
    assert git is not None
    result = stack.run_process([git, "--version"], capture=True)
    assert result.returncode == 0
    assert result.stdout.startswith("git version")


L01_COMPOSE = "infra/compose/docker-compose.l01.yml"


def add_extra_compose(root: Path) -> None:
    (root / L01_COMPOSE).write_text(
        "services:\n  roles:\n    image: z\n    restart: 'no'\n"
        "    labels: {ledgerproof.oneshot: 'true'}\n",
        encoding="utf-8",
    )


def compose_files(call: list[str]) -> list[str]:
    return [Path(call[i + 1]).name for i, arg in enumerate(call) if arg == "-f"]


def test_main_up_with_a_second_compose_file_waits_for_its_services(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_extra_compose(mini_root)
    rows = [row("db", "running", "healthy"), row("init", "exited"), row("roles", "exited")]
    fake = FakeDocker(ps_rows=rows)
    assert stack.main(["--file", L01_COMPOSE, "up"], root=mini_root, runner=fake) == 0
    assert all(
        compose_files(call) == ["docker-compose.yml", "docker-compose.l01.yml"]
        for call in fake.calls
    )

    clock = FakeTime()
    fake = FakeDocker(ps_rows=rows[:2])
    code = stack.main(
        ["--file", L01_COMPOSE, "up", "--timeout", "5"],
        root=mini_root,
        runner=fake,
        monotonic=clock.monotonic,
        sleep=clock.sleep,
    )
    assert code == 1
    assert "roles: not created yet" in capsys.readouterr().err


def test_main_pull_and_down_pass_the_second_compose_file(mini_root: Path) -> None:
    add_extra_compose(mini_root)
    for command in ("pull", "down"):
        fake = FakeDocker()
        assert stack.main(["--file", L01_COMPOSE, command], root=mini_root, runner=fake) == 0
        assert fake.calls
        assert all("docker-compose.l01.yml" in compose_files(call) for call in fake.calls)


def test_a_partial_override_of_a_base_service_keeps_what_the_base_says(
    mini_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Compose merges services key by key; so must the readiness judgement."""
    (mini_root / L01_COMPOSE).write_text(
        "services:\n  init:\n    environment: {A: b}\n    labels: ['extra=1']\n"
        "  db:\n    environment: {C: d}\n",
        encoding="utf-8",
    )
    fake = FakeDocker()  # db healthy, init exited 0
    assert stack.main(["--file", L01_COMPOSE, "up"], root=mini_root, runner=fake) == 0
    assert "stack healthy" in capsys.readouterr().out


def test_an_override_can_mark_a_service_as_a_one_shot(mini_root: Path) -> None:
    (mini_root / L01_COMPOSE).write_text(
        "services:\n  db:\n    restart: 'no'\n    labels: ['ledgerproof.oneshot=true']\n",
        encoding="utf-8",
    )
    fake = FakeDocker(ps_rows=[row("db", "exited"), row("init", "exited")])
    assert stack.main(["--file", L01_COMPOSE, "up"], root=mini_root, runner=fake) == 0
