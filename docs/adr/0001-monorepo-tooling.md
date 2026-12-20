# ADR-0001: Monorepo tooling

- **Status:** Accepted (L00, 2026-12-13)
- **Deciders:** project owner (plan approval), principal engineer

## Context

CLAUDE.md §4 fixes the repository map, and the L00 brief requires Python 3.12, uv workspaces
with one lockfile, pnpm for the workbench, and Make targets. The reference development host
is Windows 11 with GNU Make 3.81 (GnuWin32), and the repo path contains spaces and `&`. CI
runs on Linux.

## Options considered

1. **One distribution, many subpackages.** Simple, but nothing stops a service from depending
   on another's internals, and services can't be built independently.
2. **uv workspace of independent distributions sharing the `ledgerproof` PEP 420 namespace.**
   One `uv.lock`, per-package dependencies, import boundaries checkable by import-linter.
3. Poetry or Pants monorepo tooling. Heavier, with no benefit over uv for this repo.

For the task runner: Make with shell logic in recipes, `just`, `nox`, or Make with
single-command recipes that delegate to `tools/*.py`.

## Decision

- **uv workspace** (option 2). The root `pyproject.toml` is virtual (`tool.uv.package = false`)
  and depends on every member through `workspace = true` sources, so `uv sync` / `uv run`
  always materialise the full workspace. Members use the `uv_build` backend with
  `module-name = "ledgerproof.<name>"`. There is no `src/ledgerproof/__init__.py` anywhere
  (enforced by `test_no_root_namespace_init`).
- **Python `>=3.12,<3.13`** in every member (tested). `.python-version` = 3.12.
- **pnpm workspace** (`apps/*`) with one root `pnpm-lock.yaml`. `typescript` is pinned
  `~6.0.3` because `typescript-eslint` 8.75 supports `<6.1.0`; TypeScript 7 (the native
  port) is not yet supported by the lint chain.
- **Make as a thin façade.** Every recipe line is a single `uv run …` / `uv …` / `pnpm …`
  command, so it runs unchanged under `cmd.exe` (Make 3.81 on Windows without `sh`) and
  `sh` (CI). No `$(CURDIR)`, no `$(MAKE)` recursion, no make ≥ 3.82 features. All logic
  lives in `tools/*.py`, which is type-checked and tested. Targets whose layer task has not
  landed exit 2 (`tools.todo`) rather than pass silently.
- **TypeScript tools run through `node <entrypoint>`** (`tools/ts.py`), not pnpm's `.cmd`
  shims, which are fragile under `&` paths.
- **Containerised scanners.** semgrep, gitleaks, actionlint and terraform run as
  digest-pinned containers, giving identical versions on Windows and CI with no host installs.
- **Test file names are unique repo-wide** (package prefix), and pytest runs with
  `--import-mode=importlib`, which avoids module-name collisions in pytest and mypy.
- Top-level `config/` (versioned business rules, implied by C-6) and `tools/` are the only
  additions beyond §4 (approved as plan decision D6).

## Consequences

- Adding a service means adding a member directory. `uv lock` picks it up via the
  `services/*` glob, and the root dependency list plus sources must be extended (the layout
  test catches drift).
- Make 3.81 compatibility limits Makefile features. Anything non-trivial goes in Python.
- Upgrading to TypeScript 7 waits for typescript-eslint support. Revisit when the peer range
  allows it.

## Addendum (Task 3): vendored reference data

- `libs/core/src/ledgerproof/core/data/iso4217.csv` is a mechanical transform of the ISO
  4217 Maintenance Agency (SIX Group) "List One", **published 2026-09-17**, source sha256
  `33139b438657d1cee116ba737807ea71d19d6de4b90f799a09c56f0cc6a1b0ff` (both recorded in the
  CSV header). 178 codes: 165 monetary, and 13 with minor unit `N.A.`, which `Money`
  refuses. Updating it is a deliberate change: re-fetch, re-transform, and bump the expected
  counts in `test_core_currency.py`.

## Addendum 2 (Task 4): no PEP 695 syntax in semgrep-scanned code

- **Finding.** semgrep 1.189 parses any Python file that contains PEP 695 syntax
  (`type X = ...`, `def f[T]`, `class C[T]`) through a fallback in which string-literal
  *contents* bind to expression metavariables. In such files `lp-float-ban` flagged `"1.5"`
  and `"0."` as float literals. Hardening the rule with `pattern-not-inside: "..."` removed
  those, but also stopped it seeing real floats in f-strings (`f"{2.5}"`). That trades a
  false positive for a silent false negative. Both behaviours were reproduced in isolated
  probes.
- **Decision.** Keep the rule exact on semgrep's primary parser and keep every scanned file
  on that parser. `tools/tests/test_tools_syntax_guard.py` fails if PEP 695 syntax appears
  under any semgrep scan target. Use `typing.TypeAlias` (with `# noqa: UP040`) and
  `TypeVar`/`Generic` instead. The `lp-float-ban` fixture now pins both behaviours (a
  string containing `"0."` is ok; `f"{2.5}"` is flagged).
- **Revisit** when a semgrep upgrade parses PEP 695 natively: re-run the probe, then drop
  the guard and the `UP040` suppressions.

## Addendum 3 (Task 7): `lint-host` for Windows CI runners

- **Finding.** GitHub's Windows runners run Windows containers only, so the digest-pinned
  Linux containers behind `make lint` (semgrep, actionlint) cannot start there. The plan's
  `static` matrix ran `make lint typecheck` on both operating systems.
- **Decision.** `make lint` is now `lint-host` (ruff, format, import contracts, compose
  policy, eslint: no containers) followed by the containerised checks (semgrep fixtures,
  semgrep scan, actionlint). The Windows leg of `static` runs `make lint-host typecheck`;
  the Linux leg and the `float-ban` job run the containerised checks. Nothing is skipped
  silently: the matrix names the target per OS, and `tools/tests/test_tools_ci.py` pins
  that mapping. Developers on Windows with Docker Desktop still run the full `make lint`.
- **Also.** Both `static` legs check out into a directory named `a b&c`, so CI exercises
  the space-and-ampersand path risk (plan risk 5) on both operating systems. Runner images
  are pinned (`ubuntu-24.04`, `windows-2025`), not `*-latest`.
