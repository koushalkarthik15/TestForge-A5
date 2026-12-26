"use client";

import { useId, useState } from "react";
import { obj, str, number, display, type Row } from "../../lib/data";
import Value from "./Value";

const factors = [
  ["churn_rank", "Change history"],
  ["complexity", "Complexity"],
  ["coverage_gap", "Coverage gap"],
];

export default function Heatmap({ data, runId }: { data: Row[]; runId: string }) {
  const [selected, setSelected] = useState<string | null>(null);
  const chartId = useId();
  const selectedRow = data.find((row) => row.function_id === selected);

  return (
    <>
      <div className="risk-picker">
        <label>
          Function
          <select aria-label="Risk function" aria-controls={chartId}
            value={selectedRow ? str(selectedRow.function_id) : ""} disabled={!data.length}
            onChange={(event) => setSelected(event.target.value || null)}>
            <option value="">{data.length ? "Choose a function" : "No ranked functions available"}</option>
            {data.map((row) => (
              <option key={str(row.function_id)} value={str(row.function_id)}>
                {str(row.function_id)} · {number(row.risk) === null ? "unavailable" : Number(row.risk).toFixed(2)}
              </option>
            ))}
          </select>
        </label>
        {selectedRow ? (
          <Value label="Risk score" value={selectedRow} runId={runId}
            functionId={str(selectedRow.function_id)}
            why={number(selectedRow.risk) === null
              ? "Risk score unavailable because it was not recorded."
              : "This risk score is recorded in the run evidence."}
            formula={typeof selectedRow.low_history !== "boolean"
              ? "Unavailable: model-input metadata was not recorded."
              : selectedRow.low_history
                ? `(${display(obj(selectedRow.ranks).complexity)} + ${display(obj(selectedRow.ranks).coverage_gap)}) / 2 = ${display(selectedRow.risk)}. Low history excludes churn.`
                : `(${display(obj(selectedRow.ranks).churn_rank)} + ${display(obj(selectedRow.ranks).complexity)} + ${display(obj(selectedRow.ranks).coverage_gap)}) / 3 = ${display(selectedRow.risk)}. Churn rank is the mean of the stored churn-count and relative-churn percentile ranks.`}>
            Risk score {number(selectedRow.risk) === null ? "unavailable" : Number(selectedRow.risk).toFixed(2)}
          </Value>
        ) : null}
      </div>
      {selectedRow ? (
        <section id={chartId} className="risk-chart" role="region" aria-label="Function risk factors">
          <h3 className="mono">{str(selectedRow.function_id)}</h3>
          <p className="muted">Recorded risk factors. Select a value to view its evidence.</p>
          <div className="risk-column-values">
            {factors.map(([key, label]) => (
              <div key={key}>
                <Value label={label} value={obj(selectedRow.ranks)[key]} runId={runId}
                  functionId={str(selectedRow.function_id)} why="Recorded risk-factor rank.">
                  {number(obj(selectedRow.ranks)[key]) === null ? "unavailable" : Number(obj(selectedRow.ranks)[key]).toFixed(2)}
                </Value>
                {number(obj(selectedRow.ranks)[key]) === null ? <small className="muted"> — factor was not recorded</small> : null}
              </div>
            ))}
          </div>
          <svg className="risk-column-chart" viewBox="0 0 600 240" role="img"
            aria-label="Recorded risk-factor ranks from zero to one">
            {[0, .25, .5, .75, 1].map((tick) => (
              <g key={tick} aria-hidden="true">
                <line className="risk-gridline" x1={48} x2={600} y1={220 - tick * 200} y2={220 - tick * 200} />
                <text className="risk-axis-label" x={38} y={224 - tick * 200} textAnchor="end">{tick}</text>
              </g>
            ))}
            {factors.map(([key, label], index) => {
              const value = number(obj(selectedRow.ranks)[key]);
              return value === null ? null : (
                <rect className="risk-column" key={key} x={105 + index * 184}
                  y={220 - value * 200} width={70} height={value * 200}>
                  <title>{label}</title>
                </rect>
              );
            })}
          </svg>
          <div className="risk-column-labels">
            {factors.map(([key, label]) => <span key={key}>{label}</span>)}
          </div>
        </section>
      ) : null}
    </>
  );
}
