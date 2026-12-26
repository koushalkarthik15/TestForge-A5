import { number, obj, percent, str, type Row } from "../../lib/data";
import Value from "./Value";

export default function MeasurementChanges({
  quality,
  runId,
  functionId,
}: {
  quality: Row;
  runId: string;
  functionId: string;
}) {
  const measurements = [
    {
      label: "Line coverage",
      before: obj(quality.coverage_before).line_fraction,
      after: obj(quality.coverage_after).line_fraction,
    },
    {
      label: "Branch coverage",
      before: obj(quality.coverage_before).branch_fraction,
      after: obj(quality.coverage_after).branch_fraction,
    },
    {
      label: "Test strength",
      before: obj(quality.baseline).raw,
      after: obj(quality.current).raw,
    },
  ];
  return (
    <section className="card measured-changes">
      <h2>Measured changes</h2>
      <div className="measurement-grid">
        {measurements.map((metric) => (
          <div key={metric.label}>
            <h3>{metric.label}</h3>
            {(["before", "after"] as const).map((phase) => (
              <div className={`measurement-row ${phase}`} key={phase}>
                <span className="muted">
                  {phase === "before" ? "Before" : "After"}
                </span>
                <Value
                  label={`${metric.label} ${phase}`}
                  value={metric[phase]}
                  runId={runId}
                  functionId={functionId}
                  references={["report.json"]}
                >
                  {percent(metric[phase])}
                </Value>
                {number(metric[phase]) !== null ? (
                  <meter
                    aria-label={`${metric.label} ${phase}`}
                    aria-valuetext={percent(metric[phase])}
                    value={Number(metric[phase])}
                    max={1}
                  />
                ) : (
                  <small className="measurement-note muted">
                    unavailable —{" "}
                    {metric.label === "Test strength" &&
                    phase === "before" &&
                    quality.mutation_baseline_note
                      ? str(quality.mutation_baseline_note)
                      : "A numeric value is absent from this stored measurement."}
                  </small>
                )}
              </div>
            ))}
          </div>
        ))}
      </div>
      {quality.mutation_baseline_note ? (
        <p className="muted">{str(quality.mutation_baseline_note)}</p>
      ) : null}
      <p className="muted">
        {str(quality.coverage_scope) || "Function-scoped stored measurements."}
      </p>
    </section>
  );
}
