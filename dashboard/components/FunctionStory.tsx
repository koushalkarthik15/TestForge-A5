import { obj, list, str, number, percent, type Row, stages } from "../lib/data";
import { verdict, statusLabel } from "../lib/status";
import KpiCard from "./shared/KpiCard";
import StatusPill from "./shared/StatusPill";
import StageStep from "./shared/StageStep";
import Value from "./shared/Value";
import DiffViewer from "./shared/DiffViewer";
import MutantList from "./shared/MutantList";
import UnavailableNote from "./shared/UnavailableNote";
import Summary from "./shared/Summary";
import Disclosure from "./shared/Disclosure";
import { FunctionPicker, SectionNavigation } from "./shared/FunctionNavigation";
import MeasurementChanges from "./shared/MeasurementChanges";

export default function FunctionStory({
  run,
  explanation,
  risk,
  quality,
  ai,
}: {
  run: Row;
  explanation: Row;
  risk: Row[];
  quality: Row[];
  ai?: Row;
}) {
  const state = obj(explanation.state),
    id =
      str(state.function_id) ||
      str(obj(explanation.indexed_function).function_id),
    runId = str(run.run_id);
  const story = obj(explanation.story),
    projected = story.schema_v === 1 ? list(story.stages) : [],
    feedback = story.schema_v === 1 ? obj(story.feedback) : {};
  const attempts = list(explanation.attempts),
    events = list(explanation.timeline),
    scores = obj(quality.find((row) => row.function_id === id)?.current),
    counts = obj(scores.counts);
  const selected = Array.isArray(run.selected_function_ids)
    ? (run.selected_function_ids as string[])
    : null;
  const index = risk.findIndex((row) => row.function_id === id),
    rank = index < 0 ? null : index + 1;
  const kept = attempts.filter((row) => row.kept === true),
    valid = attempts.filter((row) => row.valid === true),
    diagnoses = attempts.filter((row) => row.critic);
  const rejected = attempts.filter((row) => row.kept === false),
    names = id.split("::"),
    reason = str(state.reason_code),
    final = verdict(str(state.status), reason);
  const caught = number(counts.KILLED),
    timeout = number(counts.TIMEOUT),
    survived = number(counts.SURVIVED),
    suspected = number(counts.SUSPECTED_EQUIVALENT);
  // Counts format the backend's partition; the raw rate always comes from quality.current.raw.
  const caughtCount =
    number(scores.raw) === null ? null : (caught ?? 0) + (timeout ?? 0);
  const denominator =
    scores.raw === null || scores.raw === undefined
      ? null
      : (caught ?? 0) + (timeout ?? 0) + (survived ?? 0) + (suspected ?? 0);
  const storageKey = `forge-function:${runId}:${id}`;
  const functionQuality = quality.find((row) => row.function_id === id) ?? {};
  const refs = (type: string) =>
    events
      .filter((e) => e.event === type)
      .flatMap((e) =>
        Array.isArray(e.evidence) ? (e.evidence as string[]) : [],
      );
  const eventNames = [
    "RISK_COMPUTED",
    "RUN_STARTED",
    "ATTEMPT_STARTED",
    "VALIDITY_CHECKED",
    "CRITIC_DIAGNOSED",
    "TEST_ACCEPTED",
    "MUTATION_COMPLETED",
    "FUNCTION_FINISHED",
  ];
  const sentences = [
    rank === null
      ? "Not measured — unavailable: ranking is not recorded."
      : `Ranked ${rank} of ${risk.length} functions by risk.`,
    selected?.includes(id)
      ? `Picked for this run with ${selected.length - 1} other functions.`
      : "selection not recorded",
    `${attempts.length} attempts and ${number(obj(state.counters).llm_calls) ?? "unavailable"} model calls. Each attempt used the function code and the failures from the attempt before.`,
    `${valid.length} of ${attempts.length} tests passed the checks.`,
    `${diagnoses.length} diagnosis responses recorded.`,
    `${kept.length} kept, ${rejected.length} rejected.`,
    caughtCount !== null && denominator !== null
      ? `${caughtCount} of ${denominator} sampled mutants caught on the selected tests. Target ${percent(state.mutation_target)}.`
      : "Not measured — unavailable: no mutation measurement is recorded.",
    final ??
      "Not measured — unavailable: no supported final verdict is recorded.",
  ];
  return (
    <>
      {story.schema_v !== undefined && story.schema_v !== 1 ? (
        <UnavailableNote reason="Unsupported story projection schema. Update the dashboard before interpreting stage outcomes." />
      ) : null}
      <div className="function-heading">
        <div>
          <h1>{names[1]?.split(".").at(-1) ?? "Function"}</h1>
          <p className="muted mono">in {names[0]}</p>
          <div className="badges">
            <StatusPill
              code={str(state.status)}
              evidence={{
                value: state,
                runId,
                functionId: id,
                references: refs("FUNCTION_FINISHED"),
              }}
            />
            {reason && statusLabel(reason).word !== "Not measured" ? (
              <StatusPill
                code={reason}
                evidence={{ value: state, runId, functionId: id }}
              />
            ) : null}
          </div>
        </div>
        <FunctionPicker
          runId={runId}
          functionId={id}
          functions={list(run.functions)}
        />
      </div>
      <p className="function-verdict" data-function-verdict>
        <Value
          label="Recorded final verdict"
          value={state}
          runId={runId}
          functionId={id}
          references={refs("FUNCTION_FINISHED")}
        >
          {final ??
            "Not measured — unavailable: no supported final verdict is recorded."}
        </Value>
      </p>
      <p className="muted">
        Assertion provenance:{" "}
        {attempts.some((row) => row.label === "CHARACTERISATION") ? (
          <Value label="Assertion provenance" value={attempts} runId={runId}>
            Characterisation — observed behaviour, not a specification oracle
          </Value>
        ) : (
          <Value label="Assertion provenance" value={attempts} runId={runId}>
            See recorded assertion bases
          </Value>
        )}
      </p>
      <div className="kpis" data-function-kpis>
        <KpiCard
          label="Risk rank"
          value={rank}
          sub={
            rank === null
              ? "unavailable: ranking not recorded"
              : `of ${risk.length} eligible functions`
          }
          evidence={{
            value: risk[index],
            runId,
            functionId: id,
            references: ["analysis/report.json"],
          }}
        />
        <KpiCard
          label="Tests kept"
          value={state.accepted_tests === undefined ? null : kept.length}
          sub="Stored accepted test candidates"
          evidence={{
            value: kept,
            runId,
            functionId: id,
            references: refs("TEST_ACCEPTED"),
          }}
        />
        <KpiCard
          meterTarget={number(state.mutation_target) ?? undefined}
          meterValue={number(scores.raw) ?? undefined}
          label="Test strength"
          value={number(scores.raw) === null ? null : percent(scores.raw)}
          sub={`Target ${percent(state.mutation_target)} · selected tests`}
          evidence={{
            value: scores,
            runId,
            functionId: id,
            references: refs("MUTATION_COMPLETED"),
            formula:
              "(KILLED + TIMEOUT) / (KILLED + TIMEOUT + SURVIVED + SUSPECTED_EQUIVALENT). NOT_COVERED, UNRUN and ERROR are excluded. Displayed raw rate is returned by the backend.",
          }}
        />
        <KpiCard
          label="Model calls"
          value={obj(state.counters).llm_calls}
          sub="Recorded logical calls, including replay"
          evidence={{
            value: obj(state.counters),
            runId,
            functionId: id,
            references: refs("LLM_CALL"),
          }}
        />
      </div>
      <MeasurementChanges
        quality={functionQuality}
        runId={runId}
        functionId={id}
      />
      <SectionNavigation storageKey={`${storageKey}:section`} />
      <div className="story-layout">
        <Disclosure
          section="story"
          title="Function story"
          storageKey={`${storageKey}:story`}
          defaultOpen
        >
          <ol className="timeline">
            {stages.map((name, i) => (
              <StageStep
                stage={projected[i]}
                key={name}
                name={name}
                index={i + 1}
                sentence={sentences[i]}
                evidence={{
                  title: name,
                  why:
                    i === 7
                      ? "The sentence maps the stored final state and reason."
                      : "The sentence formats the stored events and observations for this stage.",
                  value: {
                    state,
                    events: events.filter((row) => row.event === eventNames[i]),
                    risk: explanation.risk,
                    quality: quality.find((row) => row.function_id === id),
                  },
                  references: refs(eventNames[i]),
                  runId,
                  functionId: id,
                }}
              />
            ))}
          </ol>
          <p>
            Test strength{" "}
            <Value
              label="Final raw mutation score"
              value={scores.raw}
              runId={runId}
              references={refs("MUTATION_COMPLETED")}
            >
              {percent(scores.raw)}
            </Value>{" "}
            on selected tests. Target{" "}
            <Value
              label="Mutation target"
              value={state.mutation_target}
              runId={runId}
            >
              {percent(state.mutation_target)}
            </Value>
            .
          </p>
          {!state.mutation_baseline ? (
            <UnavailableNote reason="No measured pre-bootstrap mutation baseline. This is not zero." />
          ) : null}
        </Disclosure>
        <aside id="function-summary" className="summary-pane">
          <Summary ai={ai} run={{ ...run, functions: [state] }} />
        </aside>
      </div>
      <Disclosure
        section="changes"
        title="Test changes"
        storageKey={`${storageKey}:changes`}
      >
        {!list(explanation.test_diffs).length ? (
          <p className="muted">
            No candidate test changes were recorded for this function.
          </p>
        ) : null}
        {list(explanation.test_diffs).map((row) => (
          <div key={str(row.attempt_id)}>
            <p className="mono">
              Candidate{" "}
              <Value
                label="Attempt identity"
                value={row.attempt_id}
                runId={runId}
              />
            </p>
            <DiffViewer diff={str(row.diff)} />
          </div>
        ))}
      </Disclosure>
      <Disclosure
        section="mutants"
        title="Mutants"
        storageKey={`${storageKey}:mutants`}
      >
        <MutantList data={list(explanation.mutants)} runId={runId} />
      </Disclosure>
      <Disclosure
        section="suggestions"
        title="Model suggestions"
        storageKey={`${storageKey}:suggestions`}
      >
        {!diagnoses.length ? (
          <p className="muted">
            No model suggestions were recorded for this function.
          </p>
        ) : null}
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Attempt</th>
                <th>Plain summary</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {diagnoses.map((row) => (
                <tr key={str(row.attempt_id)}>
                  <td>
                    <Value
                      label="Suggestion attempt"
                      value={row.number}
                      runId={runId}
                    />
                  </td>
                  <td>
                    <Value
                      label="Model suggestion"
                      value={row.critic}
                      runId={runId}
                      references={refs("CRITIC_DIAGNOSED")}
                    >
                      {str(obj(row.critic).diagnosis).replaceAll("_", " ") ||
                        "Suggestion unavailable"}
                    </Value>
                  </td>
                  <td>
                    <span className="pill neu">
                      <Value
                        label="Unapplied model suggestion"
                        value={row.critic}
                        runId={runId}
                      >
                        {feedback[str(row.attempt_id)] === "FEEDBACK_USED"
                          ? "Feedback used in accepted retry"
                          : feedback[str(row.attempt_id)] ===
                              "FEEDBACK_RECORDED"
                            ? "Feedback recorded"
                            : "Not measured"}
                      </Value>
                    </span>
                    {obj(row.critic).suspects_source_bug === true ? (
                      <span className="pill bad">
                        <Value
                          label="Model source-bug suspicion"
                          value={row.critic}
                          runId={runId}
                        >
                          Flagged as possible source bug
                        </Value>
                      </span>
                    ) : null}
                    {/change the condition|source|update `/.test(
                      str(obj(row.critic).fix_instruction).toLowerCase(),
                    ) ? (
                      <span className="pill warn">
                        <Value
                          label="Unapplied source-change suggestion"
                          value={row.critic}
                          runId={runId}
                        >
                          Suggests a source change
                        </Value>
                      </span>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Disclosure>
      {diagnoses.some((row) =>
        /change the condition|source|update `/.test(
          str(obj(row.critic).fix_instruction).toLowerCase(),
        ),
      ) ? (
        <p className="scope">
          Source edits are not allowed. The suggestion was not applied and the
          source file is unchanged.
        </p>
      ) : null}
    </>
  );
}
