# TestForge

Risk-guided, mutation-verified multi-agent unit test generation for Python.

TestForge analyzes a Python repository, ranks eligible functions by an explainable risk score (coverage gap, cyclomatic complexity, and Git churn), generates and iteratively repairs `pytest` tests using a LangGraph Writer/Critic workflow, and verifies test strength against sampled mutants inside a hardened Docker sandbox. All target sources and existing tests remain untouched; new tests are written separately under `generated/` with reproducible evidence and replay caches.

## Features

- **Explainable Risk Prioritization:** AST indexing, Radon cyclomatic complexity, `coverage.py` line/branch contexts, and fixed-window Git churn combined into a deterministic `R0` risk ranking.
- **Multi-Agent Generation & Repair:** LangGraph orchestrates **Writer** and **Critic** LLM roles through a provider interface supporting Groq and Gemini, with offline **replay as the default mode**.
- **Deterministic Validation & Autofix:** AST safety gates, 11-category failure classification, bounded mechanical autofix rules, and repeated execution checks (collection + 3 runs) to reject flaky or invalid candidates.
- **Isolated Mutation Verification:** Hardened Docker containers (`--network none`, `--read-only`, `--cap-drop ALL`, non-root user, in-memory `tmpfs` copies) run sampled mutants (capped at 30 per function by default) with a two-canary sanity protocol and survivor-only re-runs.
- **Pluggable Mutation Backends:** Pinned **Cosmic Ray 8.7.0** (default), with optional **mutmut 3.8.1** and **inhouse 1.0.0** backends gated by certification receipts.
- **Reproducible Evidence & Replay:** SQLite run store (`run.sqlite`), LangGraph checkpoints (`checkpoints.sqlite`), hash-addressed artifacts, event logs, unified patches (`generated.patch`), and deterministic offline provider replay caches.
- **Local Analytics Dashboard:** Read-only FastAPI backend and Next.js 16 dashboard for exploring runs, risk rankings, mutation results, diffs, and function-level decision trails.

## Architecture

```text
Target Python Repo (read-only)
        │
        ▼
  Analysis & R0 Risk Ranking   (AST, coverage.py, Radon, Git churn)
        │
        ▼
  Writer / Critic Loop         (LangGraph + AST safety gate + failure classifier)
        │
        ▼
  Docker Mutation Sandbox      (Cosmic Ray / mutmut / inhouse + canary protocol)
        │
        ▼
  SQLite RunStore & Artifacts  ──►  CLI (explain / derive)  &  API / Dashboard
```

## Requirements

- **Python** `3.12+`
- **Docker** (required for `run`, `evaluate`, `mutation-check`, `mutation-compare`, and container-gated tests)
- **Node.js** `24.x` (required only for the optional web dashboard)
- **Git** (used for churn history analysis)
- **API Key** (`GROQ_API_KEY` or `GEMINI_API_KEY`) — required only for `--mode live-record`; offline replay and analysis need no credentials.

## Installation

```bash
git clone <repo-url>
cd TestForge
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.lock
.venv/bin/python -m pip install -e . --no-deps
```

Verify the offline setup:

```bash
make verify
# or, if make is unavailable:
.venv/bin/python scripts/verify.py
```

### Optional: Environment Variables

Copy `.env.example` to `.env` if you plan to record live LLM responses:

```bash
cp .env.example .env
```

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY` | API key for `--provider groq` in `--mode live-record` |
| `GEMINI_API_KEY` | API key for `--provider gemini` in `--mode live-record` |
| `TESTFORGE_DOCKER_TESTS` | Set to `1` to enable Docker-gated mutation contract tests |
| `TESTFORGE_API_PORT` | API port baked into dashboard builds (default: `8000`) |

Never commit `.env` or API keys. Live generation sends redacted code context to the selected provider.

### Optional: Mutation Docker Images

Build the default Cosmic Ray execution image:

```bash
docker build -t testforge-mutation:cosmic-ray-warning-provenance-v1 docker/mutation
```

Build the optional backend image (`mutmut` / `inhouse`):

```bash
docker build \
  --build-arg REQUIREMENTS=requirements.optional.lock \
  -t testforge-mutation:optional-warning-provenance-v1 \
  docker/mutation
```

> **Note:** Enablement receipts under `docs/verification/*-enablement.json` bind certification to a specific image ID and implementation fingerprint. Locally rebuilt images produce a different image ID and will be treated as experimental until recertified against the container contract tests.

## Quick Start

### 1. Create a Demo Fixture Repository

Generate the synthetic demo repository (refuses to overwrite existing directories):

```bash
.venv/bin/python scripts/make_demo_repo.py demo_repo
```

### 2. Analyze a Trusted Local Repository (Dev Mode)

```bash
testforge analyze demo_repo \
  --output artifacts/demo-analysis \
  --trusted-dev \
  --as-of 2026-10-31T23:59:59+05:30 \
  --top 3
```

Output directories must be new and outside the target repository.

### 3. Generate & Repair Tests (Offline Replay)

Use the included recording cache with no API key or network access (methods `B` and `C` are validity-only / coverage-only dev modes):

```bash
testforge generate demo_repo \
  --output artifacts/demo-replay-c \
  --cache tests/golden/provider_recordings \
  --method C \
  --trusted-dev \
  --function-id demo/pricing.py::unit_price \
  --as-of 2026-10-31T23:59:59+05:30
```

Replay is the default and fails explicitly on cache miss or integrity mismatch (no live fallback). Pass `--mode live-record` with a fresh `--cache` directory and configured API key to record new provider responses.

### 4. Run Full Mutation-Verified Pipeline (Docker)

```bash
testforge run demo_repo \
  --output artifacts/demo-tf \
  --cache <replay-or-new-cache-dir> \
  --method TF \
  --mutation-backend cosmic-ray
```

You can also invoke `testforge run` with no positional arguments for guided interactive setup. Use `--install-target`, `--test-extra`, or `--requirements-file` when a target repository requires dependency preparation.

### 5. Inspect Stored Results & Run the Dashboard

Start the loopback API (requires no Docker or LLM credentials for browsing stored runs):

```bash
testforge serve --runs artifacts/demo-tf --port 8000
```

In a second terminal, build and start the Next.js dashboard (see [dashboard/README.md](dashboard/README.md) for details):

```bash
npm --prefix dashboard install
TESTFORGE_API_PORT=8000 npm --prefix dashboard run build
npm --prefix dashboard run start
```

Open `http://127.0.0.1:3000`.

## CLI Reference

All commands are available via `testforge` or `.venv/bin/python -m testforge.cli`:

| Command | Description |
|---|---|
| `analyze` | Run static indexing, baseline coverage, Git churn, and `R0` risk ranking (`--trusted-dev`) |
| `generate` | Run method `B` or `C` generation/repair in dev mode; replay by default (`--trusted-dev`) |
| `mutation-check` | Run an isolated Docker mutation checkpoint on a single function (no LLM calls) |
| `run` | Run full mutation-verified `TF` / `TF-R` pipeline in Docker; replay by default |
| `evaluate` | Run isolated, recorded multi-method (`A`/`B`/`C`/`TF`/`TF-R`) comparisons |
| `mutation-compare` | Measure certified enabled mutation backends in separate scopes without ranking |
| `orchestration-measure` | Run small-fixture orchestration ablation measurements |
| `explain` | Print the stored decision trail for a function from a completed run directory |
| `derive` | Rebuild derived SQLite metric and dashboard views for a stored run |
| `serve` | Serve the local read-only versioned API on loopback (default port `8000`) |

Run `testforge <command> --help` for full flag documentation.

## Configuration

Default thresholds and runtime parameters live in [config/defaults.yaml](config/defaults.yaml) and are recorded per run. Pass `--config path/to/override.yaml` to override values.

Key defaults:

| Setting | Default | Description |
|---|---|---|
| `mutation_backend` | `cosmic-ray` | Mutation engine (`cosmic-ray`, `mutmut`, or `inhouse`) |
| `mutant_cap` | `30` | Maximum sampled mutants per function |
| `tau` | `0.70` | Target mutation score threshold |
| `max_attempts` | `4` | Maximum generation/repair attempts per function |
| `validity_reruns` | `3` | Repeated executions to detect flaky tests |
| `test_timeout_s` | `30` | Per-test execution timeout (seconds) |
| `churn_window_days` | `180` | Git history window for churn scoring |
| `sandbox_memory_mb` | `1024` | Container memory limit (MiB) |
| `top_n` | `10` | Default number of ranked functions selected |

## Safety & Execution Model

- **Target Immutability:** TestForge never modifies target source files or existing tests. Pre- and post-execution SHA-256 hashes verify integrity; generated tests are exported under `generated/` and as `generated.patch`.
- **Dev Mode (`--trusted-dev`):** `analyze` and `generate` execute in disposable temporary copies with cleaned environments and process limits. They are **not an OS security boundary** and must only be used on trusted local repositories.
- **Docker Sandbox (`run`, `mutation-check`, `evaluate`):** Executes inside non-root, read-only, capability-dropped, network-disabled containers with writable in-memory `tmpfs` copies copied via tar stream over stdin.
- **Replay by Default:** Generation and evaluation default to offline cache replay and fail closed on missing or corrupted entries.

## Testing & Verification

```bash
# Lint, format check, strict mypy (testforge + scripts), unit/integration/mutation, and golden tests
make verify

# Include Docker-gated container and mutation contract tests
TESTFORGE_DOCKER_TESTS=1 make verify

# Dashboard checks
npm --prefix dashboard run typecheck
npm --prefix dashboard run lint
```

## Project Structure

```text
testforge/
  analysis/        # AST indexing, coverage baseline, Git churn, R0 risk ranking
  api/             # Read-only loopback FastAPI service for stored runs
  cli/             # CLI commands, interactive setup, progress & stop explanations
  core/            # Config, event envelope, reason codes, state & migrations
  eval/            # Multi-method evaluation runner, accounting & backend comparison
  exec/            # Safety gate, autofix, classifier, validity & dependency prep
  gen/             # Writer/Critic prompts, context builder, LLM providers & replay
  graph/           # LangGraph workflow, routing and end-of-run invariants
  mutation/        # Backends (cosmic-ray, mutmut, inhouse), container & scoring
  presentation/    # Read-only stored summary validation and projection
  store/           # SQLite RunStore, derived views, patches & hash-addressed artifacts
config/            # Authoritative YAML defaults, profiles & testability heuristics
dashboard/         # Next.js 16 analytics UI and Playwright specs
docker/            # Mutation and evaluation Dockerfiles and locked requirements
scripts/           # Verification harness, schema generator, demo repo generator
tests/             # Unit, integration, mutation contract, and golden replay suites
docs/              # Tracked contract files (EVENTS.md, JSON schemas, enablement receipts)
```
