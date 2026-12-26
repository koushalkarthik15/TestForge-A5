# Events — schema v3

The event envelope is defined by testforge/core/events.py. Generated JSON schema:
schemas/event-v3.json. Frozen v1/v2 remain available. Changes require a schema version bump and migration.

Decision events require a fixed reason code. Observational events may omit it.
Nonempty identifiers, timezone-aware timestamps, nonnegative counters and
hash-addressed artifact references are validated. Evidence storage/redaction are implemented at workflow boundaries; the envelope
alone provides no redaction.

## Event types

RUN_STARTED, BASELINE_COMPLETED, PREFLIGHT_OK, FUNCTION_INDEXED, RISK_COMPUTED, TARGETS_SELECTED, ATTEMPT_STARTED, LLM_CALL, SAFETY_CHECKED, TEST_EXECUTED, FAILURE_CLASSIFIED, AUTOFIX_APPLIED, CRITIC_DIAGNOSED, VALIDITY_CHECKED, GAIN_MEASURED, TEST_ACCEPTED, TEST_REJECTED, MUTATION_COMPLETED, MUTATION_CANARY_CHECKED, MUTATION_EARLY_STOP, FUNCTION_FINISHED, ESCALATED, ASSUMPTION_VIOLATED, INVARIANT_CHECKED, RUN_FINISHED

## Fixed reason codes

- SKIP_TRIVIAL
- SKIP_ASYNC
- SKIP_LOW_TESTABILITY
- SKIP_BASELINE_FAILING
- SKIP_TEST_CODE
- SKIP_COMPLEX_SETUP
- SKIP_GLOBAL_STATE
- SKIP_BUDGET
- FAIL_SYNTAX
- FAIL_COLLECTION
- FAIL_IMPORT_LOCAL
- FAIL_IMPORT_THIRD_PARTY
- FAIL_FIXTURE
- FAIL_SOURCE_EXCEPTION
- FAIL_ASSERTION_MISMATCH
- FAIL_TIMEOUT
- FAIL_UNKNOWN
- SAFETY_WARN
- SAFETY_BLOCK
- ACCEPT_MARGINAL_GAIN
- REJECT_NO_GAIN
- REJECT_FLAKY
- REJECT_INVALID
- STOP_MUTATION_TARGET_MET
- STOP_MUTATION_TARGET_IMPOSSIBLE
- ERROR_CANARY_FAILED
- ERROR_FLAKY_BASELINE
- STOP_TARGET_MET
- STOP_PLATEAU
- STOP_REPETITION
- ESCALATE_RETRY_CAP
- ESCALATE_POSSIBLE_SOURCE_BUG
- ESCALATE_ENVIRONMENT

## v1 to v2 migration

User-approved change: SAFETY_WARN is a non-blocking reason on SAFETY_CHECKED.
Event fields and event types are unchanged. SAFETY_BLOCK takes precedence.
`testforge.core.migrations.read_event` validates historical/current envelopes and now returns v4.
It rejects unknown versions and SAFETY_WARN labelled as v1, and never rewrites the
input artifact. Frozen event-v1.json and golden v1 input remain preserved.
See decisions/day1-event-v2.md for the reviewed change. Success observations use
an empty decision and no reason; no extra success reason codes were added.


## v2 to v3: approved mutation decision M9

Authority: decisions/D15.md, decisions/D25.md and the preserved approved source.
Adds MUTATION_CANARY_CHECKED and MUTATION_EARLY_STOP, with four reasons:

- ERROR_CANARY_FAILED: canary behavior differs from required SURVIVED/KILLED result.
- ERROR_FLAKY_BASELINE: selected unmutated tests are not stable in 3/3 runs.
- STOP_MUTATION_TARGET_MET: iteration-only lower-bound early stop.
- STOP_MUTATION_TARGET_IMPOSSIBLE: iteration-only upper-bound early stop.

An early-stop observation does not substitute for the required exact final pass or
justify a final target-met status without mutation evidence. Registry additions are
not claims of implemented canary/early-stop behavior.

Event fields remain unchanged. The future orchestrator must record backend/version
with each MUTATION_COMPLETED event and its manifest/metrics payloads; metadata
validation and execution are pending the mutation implementation plan.

read_event preserves source input, migrates v1/v2 to v3 and rejects new mutation
reasons/types falsely labelled as historical. V1 still rejects SAFETY_WARN. Frozen
old schemas and golden inputs remain untouched. Function-state reason enum expands
in schema v4; state_migrations reads foundation v1/v2 and Day 2 v3 without rewriting
artifacts, rejecting new reasons labelled before v4. Mutation-unavailable states
still cannot claim DONE_TARGET_MET. No numeric mutation values are invented.


## Deferred Day 2 checkpoint execution

mutation-check now emits MUTATION_CANARY_CHECKED and MUTATION_COMPLETED, and
ESCALATED for observed checkpoint failures. The v3 envelope is unchanged. Its
existing evidence field resolves hash-addressed JSON containing backend/version,
canary execution or complete selected-test mutation results. This is not the
future dashboard/metrics payload extension. Early-stop vocabulary is registered
but pipeline iteration does not emit early-stop events yet. No FunctionState
mutation measurements or DONE_TARGET_MET statuses are fabricated.

## v3 to v4: Day 3 integration

Approved in milestones/day3-plan.md; see decisions/day3-contracts.md.

- Paired mutation_backend and mutation_backend_version identify the native tool.
  New MUTATION_COMPLETED envelopes require them; full TF records them throughout
  its run. Existing enum/reason vocabulary is unchanged.
- legacy_schema_v identifies a source v1/v2/v3 envelope migrated in memory. Its
  absent backend metadata remains unknown. Historical inputs/schemas stay frozen.
- Full TF emits baseline/current mutation, canary, iteration early-stop, actual
  gain/acceptance/rejection, escalation and all seven invariant observations.
  An iteration stop is never a final target-met assertion.
- Candidate gain counts only kills against previously confirmed survivors or
  NOT_COVERED sites. Prior UNRUN/ERROR cannot establish a causal new kill; those
  unknowns are excluded from the claimed marginal-kill list.
- Final mutation records include UNRUN/bounds if a budget prevents completion.
  Suspected equivalent flags remain raw survivors and are explicitly unproven.
- FunctionState v5 and store v2 migrations preserve missing historical evidence.
  Event references resolve actual hash-addressed validity, diagnosis and mutation
  artifacts. Accepted-test invariants check passing three-run evidence, not just
  an accepted flag. An invariant failure marks the run INVALID.

Day 4 evaluation export uses the existing v4 observational MUTATION_COMPLETED
schema with `node=evaluation`, backend/version and a hash-addressed payload tagged
`evaluation_measurement_v=1`. This adds no enum or envelope field. A scored payload
references the native snapshot path and SHA-256; export validates the artifact and
native snapshot hashes, final raw score and selected mutant identities. Unavailable
measurements remain explicit. Original native snapshots/events are not rewritten.

## Budget refusal evidence — 9 November 2026

A Writer/Critic invocation refused before the next HTTP request keeps the existing
SKIP_BUDGET reason and existing function terminal handling. Its LLM_CALL artifact
can contain a budget-stop error with zero network calls. Counters count only
actual transport attempts, or their recorded historical equivalents during replay.
The event envelope and FunctionState schema are unchanged.

Provider error recordings may include optional budget_stop metadata with role,
limiting setting, charged calls/tokens, limits and conservative next-request input
and output allowance. Readers accept historical records without this metadata.
A recorded refusal replays with cache_hit true and zero actual network requests.
The ordinary LLM_CALL error string carries the actionable explanation for the CLI.
Unknown token usage on failed attempts retains a conservative ledger allowance and
is distinguished from measured response usage. No new reason code is introduced.

## Warning-policy diagnostics

The 9 November warning-policy maintenance records optional `warning_policy` and
`collection_errors` fields in the pytest wrapper report artifact. `warning_policy`
has nested `schema_v` 1 and records the configuration file, declared repository
filters, command-line filters and interpreter warning options. These are observed
values. Collection diagnostics include node ID, message and path.

Mutation `status_reason` may explain a repository-promoted collection error using
that evidence. Uncertain provenance is explicitly unavailable. ERROR outcomes and
the existing error-rate health gate are retained. Event envelopes and reason-code
enums are unchanged. See `docs/decisions/warning-policy-provenance-2026-11-09.md`.
