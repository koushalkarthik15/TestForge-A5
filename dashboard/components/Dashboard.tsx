"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { api } from "../lib/api";
import { RunDirectoryContext } from "../lib/evidence-context";
import { obj, list, str, number, percent, type Row, stages } from "../lib/data";
import Sidebar from "./shared/Sidebar";
import ModeBadge from "./shared/ModeBadge";
import ExecutionBadge from "./shared/ExecutionBadge";
import ScopeLine from "./shared/ScopeLine";
import KpiCard from "./shared/KpiCard";
import Value from "./shared/Value";
import StatusPill from "./shared/StatusPill";
import UnavailableNote from "./shared/UnavailableNote";
import EvidenceTable from "./shared/EvidenceTable";
import BudgetMeter from "./shared/BudgetMeter";
import Heatmap from "./shared/Heatmap";
import Summary from "./shared/Summary";
import FunctionStory from "./FunctionStory";
import AcceptedOutput from "./shared/AcceptedOutput";
import BackendPicker from "./shared/BackendPicker";
import Disclosure from "./shared/Disclosure";

type Loaded = {
  key: string;
  runs: Row[];
  run: Row;
  views: Record<string, unknown>;
  explanation: Row;
  targets: Row;
  error: string;
};
export default function Dashboard({
  runId,
  functionId,
}: {
  runId: string;
  functionId?: string;
}) {
  const params = useSearchParams();
  const view = params.get("view") ?? "functions";
  const [feed, setFeed] = useState<{
    loading: boolean;
    events: Row[] | null;
    error: string;
  }>({ loading: false, events: null, error: "" });
  const [feedPage, setFeedPage] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [loaded, setLoaded] = useState<Loaded>({
    key: "",
    runs: [],
    run: {},
    views: {},
    explanation: {},
    targets: {},
    error: "",
  });
  const [selection, setSelection] = useState<string[]>(() =>
    readSelection(runId),
  );
  const [target, setTarget] = useState("");
  const [backend, setBackend] = useState("");
  const [job, setJob] = useState<Row>({});
  const [jobError, setJobError] = useState("");
  useEffect(() => {
    sessionStorage.setItem(
      `forge-selection:${runId}`,
      JSON.stringify(selection),
    );
  }, [selection, runId]);
  const key = `${runId}:${functionId ?? ""}:${refresh}`;
  useEffect(() => {
    const controller = new AbortController();
    const opts = { signal: controller.signal };
    const names = [
      "metrics",
      "risk",
      "baseline",
      "progress",
      "quality",
      "evaluation",
    ];
    Promise.all([
      api("/runs", opts),
      api("/targets", opts),
      ...names.map((name) =>
        api(`/runs/${encodeURIComponent(runId)}/${name}`, opts),
      ),
      ...(functionId
        ? [
            api(
              `/runs/${encodeURIComponent(runId)}/explain?function_id=${encodeURIComponent(functionId)}`,
              opts,
            ),
          ]
        : []),
    ])
      .then((values) => {
        const runs = list(values[0].data);
        const run = runs.find((r) => r.run_id === runId);
        if (!run) throw new Error("Stored run not found.");
        setLoaded({
          key,
          runs,
          run: { ...run, transport_run_directory: values[2].run_directory },
          targets: obj(values[1].data),
          views: Object.fromEntries(
            names.map((name, i) => [
              name,
              values[i + 2].available ? values[i + 2].data : null,
            ]),
          ),
          explanation: functionId ? obj(values.at(-1)?.data) : {},
          error: "",
        });
      })
      .catch((e) => {
        if (!controller.signal.aborted)
          setLoaded({
            key,
            runs: [],
            run: {},
            targets: {},
            views: {},
            explanation: {},
            error: String(e),
          });
      });
    return () => controller.abort();
  }, [key, runId, functionId]);
  useEffect(() => {
    if (!job.job_id || !["queued", "running"].includes(str(job.status))) return;
    const timer = setInterval(() => {
      api(`/jobs/${encodeURIComponent(str(job.job_id))}`)
        .then((r) => {
          const next = obj(r.data);
          setJob({ ...next, job_id: job.job_id });
          if (next.status === "completed") setRefresh((v) => v + 1);
        })
        .catch((e) => setJobError(String(e)));
    }, 1500);
    return () => clearInterval(timer);
  }, [job.job_id, job.status]);
  const run = loaded.run,
    views = loaded.views,
    functions = list(run.functions),
    risk = list(views.risk),
    quality = list(views.quality),
    counters = obj(run.counters),
    settings = obj(run.effective_config);
  const pending = loaded.key !== key;
  const replayFunctions = list(loaded.targets[target]).filter(
    (row) => row.eligible === true,
  );
  const targetMetadata = list(loaded.targets[target])[0] ?? {};
  const backendOptions = list(targetMetadata.replay_backends);
  const selectedBackend =
    backend || str(targetMetadata.default_mutation_backend);
  const selectedBackendOption = backendOptions.find(
    (option) => option.name === selectedBackend,
  );
  const backendUnavailable =
    backendOptions.length > 0 && selectedBackendOption?.available !== true;
  const replayBusy = ["queued", "running"].includes(str(job.status));
  const selected = Array.isArray(run.selected_function_ids)
    ? run.selected_function_ids
    : null;
  const functionHref = (id: string) =>
    `/runs/${encodeURIComponent(runId)}/functions/${encodeURIComponent(id)}`;
  async function loadFeed() {
    setFeed({ loading: true, events: null, error: "" });
    try {
      const replies = await Promise.all(
        functions.map((state) =>
          api(
            `/runs/${encodeURIComponent(runId)}/explain?function_id=${encodeURIComponent(str(state.function_id))}`,
          ),
        ),
      );
      const global = new Set<string>();
      const events = replies
        .flatMap((reply) => list(obj(reply.data).timeline))
        .filter((event) => {
          if (event.function_id !== null) return true;
          const identity = JSON.stringify([
            event.event,
            event.ts,
            event.evidence,
          ]);
          if (global.has(identity)) return false;
          global.add(identity);
          return true;
        })
        .sort((a, b) => str(b.ts).localeCompare(str(a.ts)));
      setFeed({ loading: false, events, error: "" });
      setFeedPage(0);
    } catch (e) {
      setFeed({ loading: false, events: null, error: String(e) });
    }
  }
  async function start() {
    setJobError("");
    try {
      const response = await api("/runs", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          target,
          function_ids: selection,
          provider: run.provider,
          model: run.model,
          method: run.method === "TF-R" ? "TF-R" : "TF",
          ...(backendOptions.length
            ? { mutation_backend: selectedBackend }
            : {}),
        }),
      });
      setJob({ ...obj(response.data), status: "queued" });
    } catch (e) {
      setJobError(String(e));
    }
  }
  return (
    <RunDirectoryContext.Provider
      value={str(run.transport_run_directory) || undefined}
    >
      <a className="skip" href="#content">
        Skip to content
      </a>
      <Sidebar
        runs={loaded.runs}
        runId={runId}
        view={functionId ? "functions" : view}
      />
      <main id="content" className="app-content">
        <div className="topbar">
          <nav aria-label="Breadcrumb">
            <Link href={`/runs/${encodeURIComponent(runId)}?view=functions`}>
              Functions
            </Link>
            {functionId
              ? ` / ${functionId.split("::")[0]} / ${functionId.split("::")[1]}`
              : ""}
          </nav>
          <div className="badges">
            <span className="pill neu">
              <Value label="Stored run status" value={run.status} runId={runId} />
            </span>
            <ModeBadge mode={run.mode} />
            <ExecutionBadge mode={run.execution_mode} />
            <span className="pill neu">
              <Value
                label="Mutation backend and version"
                value={{
                  backend: run.mutation_backend,
                  version: run.mutation_backend_version,
                }}
              >
                {run.mutation_backend
                  ? `${str(run.mutation_backend)} ${str(run.mutation_backend_version)}`
                  : "Not measured"}
              </Value>
            </span>
          </div>
        </div>
        {pending ? (
          <p role="status" className="loading">
            Loading stored evidence
          </p>
        ) : loaded.error ? (
          <section className="alert" role="alert">
            <h1>Unable to load stored evidence</h1>
            <p>{loaded.error}</p>
            <button onClick={() => setRefresh((v) => v + 1)}>Retry</button>
          </section>
        ) : (
          <>
            <ScopeLine run={run} />
            {job.job_id ? (
              <section className="card" aria-live="polite">
                <h2>Replay job</h2>
                <p className="muted">
                  This job is separate from the selected stored run.
                </p>
                {["queued", "running"].includes(str(job.status)) ? (
                  <StatusPill
                    code={str(job.status)}
                    evidence={{ value: job, runId }}
                  />
                ) : null}
                {job.status === "completed" && job.run_id ? (
                  <Link href={`/runs/${encodeURIComponent(str(job.run_id))}`}>
                    Open replay result
                  </Link>
                ) : null}
                {job.status === "failed" ? (
                  <p className="alert">
                    Replay failed. <Value label="Replay failure" value={job} />
                  </p>
                ) : null}
                {job.progress ? (
                  <EvidenceTable
                    data={Object.entries(obj(obj(job.progress).counters)).map(
                      ([name, value]) => ({ name, value }),
                    )}
                    runId={str(job.run_id)}
                  />
                ) : (
                  <p className="muted">
                    Progress unavailable until the API records it.
                  </p>
                )}
              </section>
            ) : null}
            {run.setup_failure ? (
              <p role="alert">
                <Value
                  label="Stored setup failure"
                  value={run.setup_failure}
                  runId={runId}
                  references={typeof run.readiness_artifact === "string" ? [run.readiness_artifact] : []}
                >
                  {str(obj(run.setup_failure).message)}
                </Value>
              </p>
            ) : null}
            {!["completed", "failed", "INVALID"].includes(str(run.status)) ? (
              <section className="card">
                <h1>Run activity</h1>
                <p>Run is in progress. Final results are unavailable.</p>
                <EvidenceTable
                  data={Object.entries(counters).map(([name, value]) => ({
                    name,
                    value,
                  }))}
                  runId={runId}
                />
              </section>
            ) : functionId ? (
              <FunctionStory
                ai={obj(obj(views.metrics).presentation_summary)}
                run={run}
                explanation={loaded.explanation}
                risk={risk}
                quality={quality}
              />
            ) : (
              <>
                {view === "functions" ? (
                  <section className="card">
                    <h1>Functions</h1>
                    <p className="muted">
                      The recorded cohort and its outcomes. Open a function to
                      follow its evidence.
                    </p>
                    {functions.length ? (
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Function</th>
                              <th>Result</th>
                              <th>Reason</th>
                              <th>Tests kept</th>
                            </tr>
                          </thead>
                          <tbody>
                            {functions.map((state) => (
                              <tr key={str(state.function_id)}>
                                <td>
                                  <Link
                                    href={functionHref(str(state.function_id))}
                                  >
                                    {str(state.function_id).split("::")[1]}
                                  </Link>
                                  <div className="muted mono">
                                    {str(state.function_id).split("::")[0]}
                                  </div>
                                </td>
                                <td>
                                  <StatusPill
                                    code={str(state.status)}
                                    evidence={{
                                      value: state,
                                      runId,
                                      functionId: str(state.function_id),
                                    }}
                                  />
                                </td>
                                <td>
                                  <StatusPill
                                    code={str(state.reason_code)}
                                    evidence={{ value: state, runId }}
                                  />
                                </td>
                                <td>
                                  <Value
                                    label="Accepted tests"
                                    value={
                                      Array.isArray(state.accepted_tests)
                                        ? state.accepted_tests.length
                                        : null
                                    }
                                    runId={runId}
                                  />
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <UnavailableNote reason="This stored comparison has no top-level function states. Its method results are in Comparison." />
                    )}
                  </section>
                ) : null}
                {view === "functions" ? (
                  <AcceptedOutput runId={runId} functions={functions} />
                ) : null}
                {view === "overview" ? (
                  <>
                    <h1>Overview</h1>
                    <Value
                      label="Run setup and selection"
                      value={run.setup_failure ?? run.selection ?? null}
                      runId={runId}
                      references={typeof run.readiness_artifact === "string" ? [run.readiness_artifact] : []}
                      why={typeof run.readiness_artifact === "string"
                        ? "Stored setup checks, baseline measurements, selection and mutation readiness."
                        : "Setup evidence is unavailable because this historical run did not record it."}
                    >
                      Run setup and selection
                    </Value>
                    <div className="kpis">
                      <KpiCard
                        label="Functions kept"
                        value={
                          selected
                            ? functions.filter(
                                (s) =>
                                  Array.isArray(s.accepted_tests) &&
                                  s.accepted_tests.length > 0,
                              ).length
                            : null
                        }
                        sub={
                          selected
                            ? `of ${selected.length} chosen functions`
                            : "unavailable: cohort not recorded"
                        }
                        evidence={{ value: functions, runId }}
                      />
                      <KpiCard
                        label={
                          quality.length === 1
                            ? "Selected function strength"
                            : "Function measurements"
                        }
                        value={
                          views.quality === null
                            ? null
                            : quality.length === 1
                              ? percent(obj(quality[0].current).raw)
                              : quality.length
                        }
                        sub={
                          quality.length === 1
                            ? "Stored final raw score · selected tests"
                            : "Per-function scores are shown in Quality"
                        }
                        evidence={{ value: views.quality, runId }}
                      />
                      <KpiCard
                        label="Model calls"
                        value={counters.llm_calls}
                        sub={
                          settings.max_llm_calls === null ||
                          settings.max_llm_calls === undefined
                            ? "No limit set"
                            : `of ${settings.max_llm_calls} allowed logical calls`
                        }
                        evidence={{ value: counters, runId }}
                      />
                      <KpiCard
                        label="Functions flagged"
                        value={
                          selected
                            ? functions.filter((s) => s.status === "ESCALATED")
                                .length
                            : null
                        }
                        sub="Stored escalated function states"
                        evidence={{ value: functions, runId }}
                      />
                    </div>
                    <nav className="pipeline" aria-label="Pipeline">
                      {stages.map((name, i) => (
                        <Link
                          key={name}
                          href={`/runs/${encodeURIComponent(runId)}?view=${["risk", "functions", "progress", "progress", "progress", "progress", "quality", "functions"][i]}`}
                        >
                          {name}
                        </Link>
                      ))}
                    </nav>
                    <section className="card">
                      <h2>Budget</h2>
                      <BudgetMeter
                        label="Model calls"
                        used={counters.llm_calls}
                        limit={settings.max_llm_calls}
                      />
                      <BudgetMeter
                        label="Tokens"
                        used={
                          number(counters.input_tokens) !== null &&
                          number(counters.output_tokens) !== null
                            ? Number(counters.input_tokens) +
                              Number(counters.output_tokens)
                            : null
                        }
                        limit={settings.max_total_tokens}
                      />
                      <BudgetMeter
                        label="Mutation seconds"
                        used={counters.mutation_seconds}
                        limit={settings.max_mutation_seconds}
                      />
                    </section>
                    <section className="card">
                      <h2>Selection funnel</h2>
                      <EvidenceTable
                        data={[
                          {
                            found: Array.isArray(obj(views.baseline).functions)
                              ? list(obj(views.baseline).functions).length
                              : null,
                            chosen: selected?.length,
                            kept: selected
                              ? functions.filter(
                                  (s) =>
                                    Array.isArray(s.accepted_tests) &&
                                    s.accepted_tests.length > 0,
                                ).length
                              : null,
                            flagged: selected
                              ? functions.filter(
                                  (s) => s.status === "ESCALATED",
                                ).length
                              : null,
                          },
                        ]}
                        runId={runId}
                      />
                    </section>
                    <Disclosure
                      section="overview-metrics"
                      title="Recorded quality and repair metrics"
                      storageKey={`forge-run:${runId}:overview-metrics`}
                    >
                      <EvidenceTable
                        data={Object.entries(obj(obj(views.metrics).run)).map(
                          ([name, stored]) => ({
                            measurement: name.replaceAll("_", " "),
                            value: metricDisplay(name, obj(stored).value),
                            evidence_record: stored,
                          }),
                        )}
                        columns={["measurement", "value"]}
                        runId={runId}
                      />
                    </Disclosure>
                    <Summary
                      ai={obj(obj(views.metrics).presentation_summary)}
                      run={run}
                    />
                  </>
                ) : null}
                {view === "risk" ? (
                  <>
                    <h1>Risk ranking</h1>
                    <section className="card">
                      <h2>Replay a recorded execution</h2>
                      <p>
                        Run the selected functions using recorded AI responses.
                      </p>
                      <p className="muted">
                        Replay runs tests and mutation in Docker. No new AI requests are made.
                      </p>
                      <div className="controls">
                        <label>
                          Target{" "}
                          <select
                            aria-label="Configured target"
                            value={target}
                            disabled={replayBusy}
                            onChange={(e) => {
                              setTarget(e.target.value);
                              setBackend("");
                              setSelection([]);
                            }}
                          >
                            <option value="">Choose target</option>
                            {Object.keys(loaded.targets).map((t) => (
                              <option key={t}>{t}</option>
                            ))}
                          </select>
                        </label>
                        <BackendPicker
                          options={backendOptions}
                          value={selectedBackend}
                          busy={replayBusy}
                          onChange={setBackend}
                        />
                        <button
                          disabled={!target || replayBusy}
                          onClick={() =>
                            setSelection(
                              (selected ?? []).filter((id) =>
                                replayFunctions.some(
                                  (row) => row.function_id === id,
                                ),
                              ) as string[],
                            )
                          }
                        >
                          Select recorded functions
                        </button>
                        <button
                          className="primary"
                          disabled={
                            !target ||
                            !selection.length ||
                            replayBusy ||
                            backendUnavailable
                          }
                          onClick={() => void start()}
                        >
                          Start replay
                        </button>
                      </div>
                      {Object.keys(loaded.targets).length === 0 ? (
                        <p className="muted">
                          Replay is unavailable in this viewing session. Start the replay-enabled server to run recorded functions.
                        </p>
                      ) : null}

                      <div className="scroll-list">
                        {replayFunctions.map((row) => (
                          <label key={str(row.function_id)}>
                            <input
                              disabled={replayBusy}
                              type="checkbox"
                              checked={selection.includes(str(row.function_id))}
                              onChange={(e) =>
                                setSelection((old) =>
                                  e.target.checked
                                    ? [...old, str(row.function_id)]
                                    : old.filter(
                                        (id) => id !== row.function_id,
                                      ),
                                )
                              }
                            />
                            <span className="mono">{str(row.function_id)}</span>
                            <br />
                          </label>
                        ))}
                      </div>
                      {jobError ? <p role="alert">{jobError}</p> : null}
                      {["queued", "running"].includes(str(job.status)) ? (
                        <StatusPill
                          code={str(job.status)}
                          evidence={{ value: job, runId }}
                        />
                      ) : null}
                      {job.status === "failed" ? (
                        <p className="alert">
                          Replay failed.{" "}
                          <Value label="Replay failure" value={job} />
                        </p>
                      ) : null}
                    </section>
                    <section className="card">
                      <h2>Function risk</h2>
                      <Heatmap data={risk} runId={runId} />
                      <p>
                        Choose a function to view its risk score and factor chart.
                      </p>
                    </section>
                    <Disclosure
                      section="risk-records"
                      title="Stored factors and exclusions"
                      storageKey={`forge-run:${runId}:risk-records`}
                    >
                      <EvidenceTable
                        data={risk}
                        runId={runId}
                        columns={[
                          "function_id",
                          "risk",
                          "churn_count",
                          "relative_churn",
                          "complexity",
                          "coverage_gap",
                          "low_history",
                          "ranks",
                        ]}
                      />
                    </Disclosure>
                  </>
                ) : null}
                {view === "baseline" ? (
                  <>
                    <h1>Existing tests</h1>
                    <section className="card">
                      <h2>Baseline</h2>
                      <EvidenceTable
                        data={Object.entries(
                          obj(obj(views.baseline).baseline_summary),
                        ).map(([name, value]) => ({ name, value }))}
                        runId={runId}
                      />
                    </section>
                    <Disclosure
                      section="baseline-functions"
                      title="Functions and exclusions"
                      storageKey={`forge-run:${runId}:baseline-functions`}
                    >
                      <EvidenceTable
                        data={list(obj(views.baseline).functions)}
                        runId={runId}
                        columns={[
                          "function_id",
                          "eligible",
                          "exclusion_note",
                          "complexity",
                        ]}
                      />
                    </Disclosure>
                  </>
                ) : null}
                {view === "progress" ? (
                  <>
                    <h1>Run activity</h1>
                    <section className="card">
                      <h2>Counters</h2>
                      <EvidenceTable
                        data={Object.entries(counters).map(([name, value]) => ({
                          name,
                          value,
                        }))}
                        runId={runId}
                      />
                    </section>
                    <Disclosure
                      section="activity-functions"
                      title="Function outcomes"
                      storageKey={`forge-run:${runId}:activity-functions`}
                    >
                      <EvidenceTable
                        data={functions.map((s) => ({
                          function_id: s.function_id,
                          status: s.status,
                          reason_code: s.reason_code,
                          counters: s.counters,
                        }))}
                        runId={runId}
                      />
                    </Disclosure>
                    <Disclosure
                      section="activity-events"
                      title="Stored event feed"
                      storageKey={`forge-run:${runId}:activity-events`}
                    >
                      <button
                        disabled={!functions.length || feed.loading}
                        onClick={() => void loadFeed()}
                      >
                        Load stored event feed
                      </button>
                      {!functions.length ? (
                        <UnavailableNote reason="No top-level function trail is recorded for this aggregate." />
                      ) : null}
                      {feed.loading ? (
                        <p role="status" className="loading">
                          Loading stored event feed
                        </p>
                      ) : null}
                      {feed.error ? (
                        <p role="alert" className="alert">
                          {feed.error}
                        </p>
                      ) : null}
                      {feed.events ? (
                        <>
                          <EvidenceTable
                            data={feed.events
                              .slice(feedPage * 20, (feedPage + 1) * 20)
                              .map((event) => ({
                                ...event,
                                event_label: str(event.event)
                                  .toLowerCase()
                                  .replaceAll("_", " "),
                              }))}
                            runId={runId}
                            columns={[
                              "event_label",
                              "function_id",
                              "attempt_id",
                              "ts",
                              "duration_ms",
                              "reason_code",
                            ]}
                          />
                          <div className="controls">
                            <button
                              disabled={feedPage === 0}
                              onClick={() => setFeedPage((p) => p - 1)}
                            >
                              Previous events
                            </button>
                            <button
                              disabled={
                                (feedPage + 1) * 20 >= feed.events!.length
                              }
                              onClick={() => setFeedPage((p) => p + 1)}
                            >
                              Next events
                            </button>
                          </div>
                        </>
                      ) : null}
                    </Disclosure>
                  </>
                ) : null}
                {view === "quality" ? (
                  <>
                    <h1>Quality</h1>
                    <p>
                      Suspected equivalents remain survivors in raw scores.
                      Adjusted scores do not prove equivalence.
                    </p>
                    {quality.length ? (
                      quality.map((row) => (
                        <section className="card" key={str(row.function_id)}>
                          <h2>
                            <Link href={functionHref(str(row.function_id))}>
                              {str(row.function_id).split("::")[1]}
                            </Link>
                          </h2>
                          <EvidenceTable
                            data={[
                              {
                                measurement: "Raw mutation before",
                                value:
                                  obj(row.baseline).raw === undefined
                                    ? null
                                    : percent(obj(row.baseline).raw),
                                reason: row.mutation_baseline_note,
                              },
                              {
                                measurement: "Raw mutation after",
                                value:
                                  obj(row.current).raw === undefined
                                    ? null
                                    : percent(obj(row.current).raw),
                              },
                              {
                                measurement: "Line coverage before",
                                value:
                                  obj(row.coverage_before).line_fraction ===
                                  undefined
                                    ? null
                                    : percent(
                                        obj(row.coverage_before).line_fraction,
                                      ),
                              },
                              {
                                measurement: "Line coverage after",
                                value:
                                  obj(row.coverage_after).line_fraction ===
                                  undefined
                                    ? null
                                    : percent(
                                        obj(row.coverage_after).line_fraction,
                                      ),
                              },
                              {
                                measurement: "Branch coverage before",
                                value:
                                  obj(row.coverage_before).branch_fraction ===
                                  undefined
                                    ? null
                                    : percent(
                                        obj(row.coverage_before)
                                          .branch_fraction,
                                      ),
                              },
                              {
                                measurement: "Branch coverage after",
                                value:
                                  obj(row.coverage_after).branch_fraction ===
                                  undefined
                                    ? null
                                    : percent(
                                        obj(row.coverage_after).branch_fraction,
                                      ),
                              },
                            ]}
                            columns={["measurement", "value"]}
                            runId={runId}
                          />
                          {row.mutation_baseline_note ? (
                            <p className="muted">
                              {str(row.mutation_baseline_note)}
                            </p>
                          ) : null}
                          <p>{str(row.coverage_scope)}</p>
                          <Value
                            label="Adjusted score, does not prove that the mutant is equivalent"
                            value={obj(row.current).adjusted}
                            runId={runId}
                          >
                            See adjusted score and caveat
                          </Value>
                          <Disclosure
                            section={`mutation-health-${str(row.function_id)}`}
                            title="Mutation health"
                            nested
                            storageKey={`forge-run:${runId}:${str(row.function_id)}:health`}
                          >
                            <EvidenceTable
                              data={Object.entries(obj(row.health)).map(
                                ([measurement, value]) => ({
                                  measurement,
                                  value,
                                }),
                              )}
                              runId={runId}
                            />
                          </Disclosure>
                        </section>
                      ))
                    ) : (
                      <UnavailableNote reason="Per-function quality was not recorded in this aggregate comparison. See Comparison." />
                    )}
                  </>
                ) : null}
                {view === "evaluation" ? (
                  <>
                    <h1>Comparison</h1>
                    <p>
                      Only compatible backend/version/operator-policy
                      measurements may be grouped.
                    </p>
                    {views.evaluation ? (
                      list(obj(views.evaluation).groups).map((group) => (
                        <section className="card" key={str(group.key)}>
                          <h2>
                            {group.complete
                              ? "Complete method set"
                              : "Incomplete method set"}
                          </h2>
                          <EvidenceTable
                            data={list(group.rows)}
                            runId={runId}
                          />
                        </section>
                      ))
                    ) : (
                      <UnavailableNote reason="No method comparison was recorded for this run." />
                    )}
                    {list(obj(views.evaluation).excluded).length ? (
                      <EvidenceTable
                        data={list(obj(views.evaluation).excluded)}
                        runId={runId}
                      />
                    ) : null}
                  </>
                ) : null}
              </>
            )}
          </>
        )}
      </main>
    </RunDirectoryContext.Provider>
  );
}

function readSelection(runId: string): string[] {
  try {
    if (typeof window === "undefined") return [];
    const value = JSON.parse(
      sessionStorage.getItem(`forge-selection:${runId}`) ?? "[]",
    );
    return Array.isArray(value)
      ? value.filter((item: unknown) => typeof item === "string")
      : [];
  } catch {
    return [];
  }
}

function metricDisplay(name: string, value: unknown) {
  if (number(value) === null) return null;
  if (
    name.endsWith("_rate") ||
    name.endsWith("_share") ||
    name.endsWith("_ratio")
  )
    return percent(value);
  if (name.endsWith("_delta"))
    return `${(Number(value) * 100).toFixed(1)} percentage points`;
  return Number(value).toFixed(Number.isInteger(value) ? 0 : 2);
}
