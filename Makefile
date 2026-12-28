# Ledgerproof developer entry points.
#
# Portability rule: every recipe line is ONE command (`uv run ...`, `uv ...` or
# `pnpm ...`) so it runs unchanged under cmd.exe (GnuWin32 make 3.81 on Windows)
# and sh (GNU make 4.x on CI). All logic lives in tools/*.py. Never use
# $(CURDIR) or $(MAKE) in recipes: the repo path and make's own path may
# contain spaces and '&'.

UV := uv run --frozen
# gate-L01's phase (plan P6): a phase number, or all for every phase built so far.
PHASE ?= all

.DEFAULT_GOAL := help
.PHONY: help bootstrap fmt lint-host lint typecheck test test-integration test-integration-L01 pull-L01 up-L01 test-slow check pull up down nuke generate api workbench audit secrets-scan gate-L00 gate-L01 scale-L00

help: ## list targets
	$(UV) python -m tools.make_help Makefile

bootstrap: ## install Python + JS deps from lockfiles, create local .env
	uv sync --all-packages --frozen
	pnpm install --frozen-lockfile
	$(UV) python -m tools.dev_env init

fmt: ## auto-format Python and TypeScript
	$(UV) ruff format .
	$(UV) ruff check --fix .
	$(UV) python -m tools.ts fmt

lint-host: ## lint without containers: ruff, format, import contracts, compose policy, eslint
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(UV) lint-imports --no-cache
	$(UV) python -m tools.check_compose
	$(UV) python -m tools.check_compose --file infra/compose/docker-compose.l01.yml
	$(UV) python -m tools.ts lint

lint: lint-host ## lint-host + containerised semgrep (float-ban, implicit-round, no-skip) and actionlint
	$(UV) python -m tools.semgrep --test
	$(UV) python -m tools.semgrep
	$(UV) python -m tools.actionlint

typecheck: ## mypy --strict and tsc --noEmit
	$(UV) mypy
	$(UV) python -m tools.ts typecheck

test: ## unit + property tests, then coverage gate (>= 90%, money/hash/oracle paths 100%), then workbench vitest
	$(UV) pytest -m "not integration and not slow and not integration_l01" --cov --cov-report=json:coverage.json --cov-report=term
	$(UV) python -m tools.coverage_gate --report coverage.json
	$(UV) python -m tools.ts test

test-integration: ## integration tests against the running stack (needs `make up`)
	$(UV) pytest -m integration

test-integration-L01: ## Layer 01 tests that need the L01 stack
	$(UV) pytest -m integration_l01

test-slow: ## long-running scale tests (not part of check)
	$(UV) pytest -m "slow and not integration_l01"

check: lint typecheck test test-integration ## everything required for "done" (needs `make up`)

pull: ## pull/build all pinned images (prerequisite for `make up`)
	$(UV) python -m tools.stack pull

up: ## boot the local stack and wait until healthy (< 180 s)
	$(UV) python -m tools.stack up --timeout 180

pull-L01: ## pull/build the images of the base stack plus the L01 additions
	$(UV) python -m tools.stack --file infra/compose/docker-compose.l01.yml pull

up-L01: ## boot the stack with the L01 additions, then migrate both L01 databases
	$(UV) python -m tools.stack --file infra/compose/docker-compose.l01.yml up --timeout 180
	$(UV) python -m ledgerproof.ingestion.store.migrate

down: ## stop the local stack (keeps volumes)
	$(UV) python -m tools.stack down

nuke: ## stop the local stack and delete its volumes
	$(UV) python -m tools.stack down --volumes

generate: ## chaos dataset: seed 42, 100K rows
	$(UV) lp-chaos generate --seed 42 --rows 100000 --force

api: ## L00 read-only API on 127.0.0.1:8700 (lp-api serve; --host/--port to change)
	$(UV) lp-api serve

workbench: ## L00 workbench dev server on 127.0.0.1:5173, proxying /api to the API (run `make api` too)
	$(UV) python -m tools.ts dev

audit: ## dependency vulnerability audit (pip-audit over the hashed lock export + pnpm audit)
	$(UV) python -m tools.audit

secrets-scan: ## gitleaks over the full git history (pinned, offline container, redacted)
	$(UV) python -m tools.gitleaks

gate-L00: ## L00 exit gate; writes out/gates/L00-report.json
	$(UV) python -m tools.gates.l00

gate-L01: ## L01 exit gate: make gate-L01 [PHASE=1]; writes out/gates/L01-report.json (needs the L01 stack images)
	$(UV) python -m tools.gates.l01 gate --phase $(PHASE)

scale-L00: ## L00 scale proof (CI only at 1M+): make scale-L00 SCALE_ARGS="--rows N --out DIR --report PATH [--verify] [--determinism]"
	$(UV) python -m tools.scale run $(SCALE_ARGS)
