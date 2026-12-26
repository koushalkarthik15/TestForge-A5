# TestForge

Active design: design_spec.md v1.4, consolidated from v1.2 + approved D15/D25/C1.
Original supplied v1.2 is preserved under docs/spec_history/.

TestForge ranks Python functions by explainable risk and will generate and repair
pytest tests. Day 1 analysis and Day 2 Writer/Critic generation and repair are implemented.
The deferred Day 2 checkpoint and Day 3 now provide a Cosmic Ray 8.7.0 adapter,
TestForge-owned orchestrator, full TF acceptance and real Docker integration.
Dashboard and Day 4 evaluation are delivered; current verification is in
`docs/verification/DAY4_DELIVERY.md` and `docs/handoff/UI_CURRENT.md`.
Backend enablement is bound to
the tested image and implementation; see docs/verification/mutation-day2.md.

Current local CLI-to-web showcase instructions: [run notes](docs/evaluation/LOCAL_SHOWCASE_COMMANDS.md).
Default ports are API 8000 and UI 3000.

## WSL setup

All development and execution stays in WSL2 Ubuntu:

```bash
cd /home/karthik/projects/TestForge
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.lock
.venv/bin/python -m pip install -e . --no-deps
make verify
```

If Make is unavailable: `.venv/bin/python scripts/verify.py`.
Python 3.12+ is required; this environment is checked on Python 3.14.4.
The project pins coverage 7.17.0, radon 6.0.1, LangGraph 1.2.19 and its SQLite
checkpointer 3.1.3. The lock includes their
transitive dependencies. For the trusted development commands below, target
dependencies must already exist in the venv;
target runs do not download or install packages. Simple flat and src imports are
supported. Packaging that requires an editable install/build is not automated by
this dev backend; an import/collection failure stops preflight with evidence.

## Trusted demo analysis

The supplied `artifacts/demo_repo.tar.gz` preserves the constructed demo and its
50 scripted commits. The source generator refuses to overwrite existing folders.
If a demo_repo folder is already present, use it. Otherwise generate a fresh one:

```bash
.venv/bin/python scripts/make_demo_repo.py --help
```

Analyze only trusted local fixtures with the development backend:

```bash
.venv/bin/python -m testforge.cli analyze demo_repo \
  --output artifacts/my-day1-run --trusted-dev \
  --as-of 2026-10-31T23:59:59+05:30 --top 3
```

Output directories must be new and outside the target. `--as-of` fixes the Git
history window; without it, the current UTC time is used. `--candidate` optionally
validates a hand-written `test_*.py` file. It is copied under generated/ in each
disposable execution copy; the original target stays unchanged. This checks
validity, not acceptance or source correctness. No provider-generated code is
executed by this Day 1 command.

This command is **dev mode, not safe for untrusted code**. Execution requires an
explicit flag. It uses temporary source copies, a clean environment, host/process
limits, process-group cleanup, hashes and Python audit checks for writes. These
checks are not an OS security boundary and do not provide network isolation.
This `analyze --trusted-dev` command uses the development backend. The full
`run` command uses the separate implemented Docker execution boundary; see
`docs/reports/docker_readiness.md` for availability and certification checks.

The report contains index exclusions, baseline coverage and failed tests, per-test
contexts, function/file churn, raw R0 factors and percentile ranks, selection and
preflight evidence. Reports and hash-addressed artifacts live in the chosen output
folder, alongside event JSONL. Preflight checks importability/callability only;
the optional candidate performs its own functional assertions in three runs.
Mutation values remain explicitly unavailable. Selection is for inspection, not
completed function processing. This is local execution, **not replay**.

## Implemented and verified

- Static AST indexing, D18 method filtering, configurable low-testability heuristics.
- Coverage contexts, branch/line gaps and failing-only baseline exclusions.
- Historical function-range churn with labelled file fallback; unchanged R0 formula.
- Disposable dev execution, safety lint, collection and 3-run validity checks.
- Non-blocking SAFETY_WARN, event schema v3 and non-destructive historical reader migrations.
- Ranked CLI report, import preflight and local hash-addressed evidence.

`config/defaults.yaml` and `config/testability_patterns.yaml` are authoritative;
packaged copies are kept synchronized by tests. Effective settings and hashes are
recorded per run. The original v1 schema and synthetic golden input are preserved.
The golden replay tests serialization/migration, not a full TestForge pipeline.

Day 0 live-provider pilot evidence is in docs/llm_pilot.md. It is synthetic-demo
integration evidence, not evaluation or test-correctness evidence. Keys live only
in local environment configuration. Never include them in logs or target context.
Tests run locally; future live generation sends snippets to the selected provider.
Generation now defaults to replay. Full TF demo replay is not built.
No project commits have been created.


## Day 2 generation and repair

Use the included real Writer recording without credentials or provider access:

```bash
.venv/bin/python -m testforge.cli generate demo_repo \
  --output artifacts/my-replay-C --cache tests/golden/provider_recordings \
  --method C --trusted-dev --function-id demo/pricing.py::unit_price \
  --as-of 2026-10-31T23:59:59+05:30
```

Replay is the default and fails clearly on a cache miss/integrity mismatch. The
included cache covers that function, model and initial request only; it is not a
general prerecorded provider. The same recording supports method B with --method B.
No live fallback occurs. Outputs must be new and outside the target.

For a separately authorized live recording, use --mode live-record and a fresh
--cache directory. Configure GROQ_API_KEY or GEMINI_API_KEY in the host environment
or local .env. --provider and --model select the adapter explicitly; there is no
silent provider switching. Seed, request/output limits and retry/backoff settings
are recorded. Live generation sends redacted context to the chosen provider.

B keeps valid tests without a gain requirement. C keeps valid tests only for new
line/branch coverage over baseline plus already-kept tests. Both perform combined
suite compatibility checks. Results are labelled validity-only/coverage-only;
neither is full mutation-based TestForge acceptance. Methods finish DONE_PARTIAL,
not mutation target met. Source-bug escalation is currently disabled: Critic
suspicion alone cannot trigger it. Assertion provenance labels are not proof of
correctness. New files/patches are output under generated/; original source and
existing target tests remain unchanged.

Each output directory includes report.json, events.jsonl, run.sqlite,
checkpoints.sqlite, hashed artifacts, generated/ additions and generated.patch.
Call/token counters retain recorded provider measurements during replay;
network_calls reports actual requests in the current run. Selected functions can
be limited with --top or explicit --function-id values; --sample-index distinguishes
model samples. Optional call/token budgets live in configuration. The checkpointer
persists graph progress; automatic crash-safe CLI resume/exactly-once live requests
are not claimed.

See docs/verification/day2.md for the actual one-request Groq observation, offline
replays and separately labelled synthetic Critic-repair tests. Gemini's adapter is
implemented, but Day 2 live verification used Groq only. The foundation golden
checks historical events; the provider golden checks a real response recording;
integration tests verify the complete constructed repair flow. Artifact output is
excluded from repository formatting so raw generated evidence is not rewritten.
All mutation-related deferred work is tracked in docs/mutation_backlog.md.


## Approved mutation decision

D15 selects pinned Cosmic Ray 8.7.0. D25 defines TestForge-owned orchestration and
required contract gates. Approved M9 events/reasons are registered in event v3 and
state v4; old schemas/records are preserved. The mutation checkpoint emits v3
events referencing hash-addressed backend evidence; generation state stays unchanged.
Optional mutmut 3.8.1 and inhouse 1.0.0 use the same orchestration boundary.
Their implementation and certification are recorded in docs/verification/optional-mutation-backends.md.
Demo/evaluation use requires a matching receipt and explicit human enablement.
The v1.4 change pack is recorded in docs/decisions/C1.md and consolidated into the
active spec with explicit user authorization. Original v1.2 remains archived.


## Choosing a mutation backend

Cosmic Ray remains the default. Select `cosmic-ray`, `mutmut` or `inhouse` using
`mutation_backend` in a configuration override. Both `run` and `mutation-check`
also accept `--mutation-backend`; the explicit flag overrides the configuration.

Build the optional execution image before an optional-backend checkpoint:

```bash
docker build --build-arg REQUIREMENTS=requirements.optional.lock \
  -t testforge-mutation:optional-backends-v1 docker/mutation
```

Use the existing checkpoint command below with `--mutation-backend mutmut` or
`--mutation-backend inhouse` and a fresh output directory. Checkpoint execution
reports whether the selected backend is enabled for demo/evaluation use.

Normal `run`, `evaluate` and `mutation-compare` enforce certification receipts.
Optional backends additionally need the human-reviewed `demo_approved` receipt
field. `mutation-compare` measures enabled backends in separate groups and output
directories. Each backend's mutant set and timing retain their own scope.

Historical runs and response caches retain their original Cosmic Ray identity.
Optional-backend recordings use separate cache directories with an explicit
backend/version binding. A missing or mismatched replay binding fails before
pipeline execution. Dashboard selection belongs to the subsequent UI redesign.


## Isolated mutation checkpoint

Build the pinned image from WSL Ubuntu (network access is needed at build time):

```bash
docker build -t testforge-mutation:cosmic-ray-8.7.0 docker/mutation
```

Run against the covered demo function:

```bash
.venv/bin/python -m testforge.cli mutation-check demo_repo \
  --file demo/pricing.py --start 15 --end 19 \
  --test-id tests/test_baseline.py::test_weak_tax \
  --output artifacts/my-mutation-check --mutation-backend cosmic-ray
```

The output directory must be new and outside the target. Tests execute in one
non-root, networkless container per function, using a disposable writable copy.
Original files are never mounted writable or used as mutation workspaces.
The included image supports the demo's dependencies. Other targets need their
dependencies built into a compatible image; missing dependencies fail closed.

The checkpoint performs no LLM calls and does not generate tests. It accepts
covering-test IDs; the orchestrator also accepts module/generated-test mappings
for Day 3 callers. Without a mapping it falls back to full collection.
The mutation-only checkpoint requires executed target lines; uncovered targets
fail the first-line-error canary. Full TF has the separately approved coverage bootstrap. B/C generation remains validity/coverage-only. Full TF uses the separate run
command; this checkpoint command does not perform generation or acceptance.

```bash
make verify                          # offline checks; Docker contracts skipped
TESTFORGE_DOCKER_TESTS=1 make verify  # requires the built image and Docker access
```

A missing/mismatched enablement receipt leaves the backend experimental. Contract
checkpoints can run experimentally; the registry requires all eight enabling
contracts for the tested backend version, image and implementation before demo
or evaluation enablement. Optional mutmut/inhouse remain gated by D25.

## Day 3: full TestForge

Full TF now integrates isolated generation/repair, actual mutation gain, survivor
feedback, final scoring and seven end-of-run invariants. TF-R uses the same loop
with coverage-gap ordering. Mutation is a selected-test proxy, not correctness
proof. Older B/C commands retain their explicitly labelled development behavior.

Browse retained results without Docker or provider calls, in two WSL Ubuntu terminals:

```bash
cd /home/karthik/projects/TestForge
.venv/bin/python -m testforge.cli serve --runs artifacts/day4-showcase --port 8000
```

```bash
cd /home/karthik/projects/TestForge
export PATH="$PWD/.tools/node-v24.22.2-linux-x64/bin:$PATH"
TESTFORGE_API_PORT=8000 TESTFORGE_UI_DIST_DIR=.next-verification \
NEXT_TELEMETRY_DISABLED=1 RAYON_NUM_THREADS=1 npm --prefix dashboard run dev -- --port 3000
```

Open http://127.0.0.1:3000. This separate development build output avoids overwriting an existing
local dashboard. Defaults remain API 8000 / dashboard 3000. Start controls require a configured target and a
compatible complete replay cache. The old Day 3 cache predates the revised Writer
prompt and is historical evidence; it is not a current full-flow demo cache.

```bash
.venv/bin/python -m testforge.cli explain demo/pricing.py::tax_amount \
  --run artifacts/day4-stored-ui
.venv/bin/python -m testforge.cli derive --run artifacts/day4-stored-ui --import-analysis
```

Derived views are explicit, rebuildable SQLite records. Original source evidence
stays unchanged. Quality uses the original baseline plus observed coverage from
accepted candidates where complete evidence exists, including coverage of other
functions. This is an observed union, not a claim of a final full-suite rerun.
Legacy missing evidence stays unavailable.

Day 4 includes all six dashboard views, isolated A/B/C/TF/TF-R evaluation,
measurement event exports, and serial orchestration ablations. The first humanize
comparison completed with no score improvement; its invalid B/C candidates are
retained honestly. The three-target real-provider recording and real dashboard replay passed, with
four accepted tests and identical replay output. Real-provider source-bug escalation
was not demonstrated. The corrected humanize comparison completed all fifteen cases: every method
remained at 25/27 raw score; no mutation-score gain was observed. See
docs/verification/day4.md.

Full TF requires the current backend certification receipt. Image or certified
implementation changes invalidate it and need genuine contract checks again.
Initially uncovered functions may accept a valid coverage-improving test before
mandatory canaries. Their pre-bootstrap mutation baseline is explicitly unavailable,
never zero. See docs/decisions/day4-uncovered-bootstrap-proposal.md.

No project commits have been made. Optional backends remain gated. Resume details:
docs/handoff/DAY4_PAUSED_2026-11-02.md (latest explicit pause), and
docs/verification/day4.md (chronological progress). The health reporting type errors are fixed, and corrected evaluation completed
using guarded continuation. See [Day 4 delivery](docs/verification/DAY4_DELIVERY.md) for completed
verification, replay, evidence-index scope and the human-approved comparison cut.

## Current Day 4 evidence

The real three-target recording accepted four tests; actual dashboard replay matched
its patch/decisions with zero provider requests. The corrected humanize comparison
uses one function and three paired repeats, with no observed mutation-score gain.
B and C each obtained one valid test across three repeats; TF/TF-R stopped at the
already-strong baseline without model calls. This does not establish broad model
reliability or fault-detection performance. Real-provider source-bug escalation
remains unproven; the constructed native gate test passed separately.

To enable the verified three-target replay controls, add `--target demo_repo
--cache artifacts/day4-demo-recordings` to the showcase API command and select the
recorded three-function cohort. Browsing stored results needs neither Docker nor
provider calls; starting replay requires Docker and never falls back to live.

Read-only real-repository comparison: serve
`--runs artifacts/day4-humanize-corrected-evaluation --port 8000`, then open the
Evaluation view. Stop the previous API first. Run one evaluation/test container at
a time. No project commits have been created.

Day 4 wrap-up is complete with an explicit human-approved omission of the extra
constructed five-method comparison. Its cancelled partial artifacts are not claimed
as completed results. Final verification: 184 tests plus three golden replays;
see [delivery and limitations](docs/verification/DAY4_DELIVERY.md).
