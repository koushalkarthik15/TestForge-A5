"use client";
import { useState } from "react";
import { obj, str, type Row } from "../../lib/data";
import Value from "./Value";
const names: Record<string, string> = {
  KILLED: "Caught",
  SURVIVED: "Missed",
  TIMEOUT: "Timed out",
  NOT_COVERED: "Not run by tests",
  SUSPECTED_EQUIVALENT: "Possibly equivalent",
  UNRUN: "Not run",
  ERROR: "Error",
};
export default function MutantList({
  data,
  runId,
}: {
  data: Row[];
  runId: string;
}) {
  const [filter, setFilter] = useState("all");
  return (
    <>
      <label>
        Mutant status{" "}
        <select value={filter} onChange={(e) => setFilter(e.target.value)}>
          <option value="all">All statuses</option>
          {Object.entries(names).map(([code, name]) => (
            <option key={code} value={code}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <div className="scroll-list">
        {data
          .filter((row) => filter === "all" || row.status === filter)
          .map((row) => {
            const mutant = obj(row.mutant);
            return (
              <div
                className={`mutant-row mutant-${str(row.status)}`}
                key={str(mutant.mutant_key)}
              >
                <span className="mutant-dot" aria-hidden="true" />
                <Value
                  label="Mutant result"
                  value={row}
                  runId={runId}
                  references={
                    typeof row.artifact === "string" ? [row.artifact] : []
                  }
                >
                  <span>{names[str(row.status)] ?? "Not measured"}</span>
                </Value>
                <span className="muted"> · {str(mutant.group)} · line </span>
                <Value
                  value={mutant.start_line}
                  label="Mutation source line"
                  runId={runId}
                />
                <p>
                  <Value
                    value={row.diff}
                    label="TestForge mutant diff"
                    runId={runId}
                  >
                    See changed code
                  </Value>
                </p>
              </div>
            );
          })}
      </div>
      {!data.some((row) => filter === "all" || row.status === filter) ? (
        <p className="muted">
          {data.length
            ? "No mutant records match this filter."
            : "No mutant records were stored for this function."}
        </p>
      ) : null}
      <p className="muted">
        Missed and possibly equivalent mutants count against the raw score.
        Timed-out mutants count as caught. Not run by tests, not run and errors
        are excluded.
      </p>
    </>
  );
}
