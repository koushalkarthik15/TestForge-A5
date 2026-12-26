import { str, type Row } from "../../lib/data";

export default function BackendPicker({
  options,
  value,
  busy,
  onChange,
}: {
  options: Row[];
  value: string;
  busy: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <div className="backend-picker">
      <label>
        Replay mutation backend
        <select
          aria-label="Replay mutation backend"
          value={value}
          disabled={busy || options.length === 0}
          onChange={(event) => onChange(event.target.value)}
        >
          {!options.length ? (
            <option value="">Server configured backend</option>
          ) : null}
          {options.map((option) => (
            <option
              key={str(option.name)}
              value={str(option.name)}
              disabled={option.available !== true}
            >
              {str(option.name)} {str(option.version)}
              {option.available !== true ? ` — ${str(option.reason)}` : ""}
            </option>
          ))}
        </select>
      </label>
      {options
        .filter((option) => option.available !== true)
        .map((option) => (
          <p className="muted" key={str(option.name)}>
            <span className="mono">{str(option.name)}</span> —{" "}
            {str(option.reason)}
          </p>
        ))}
    </div>
  );
}
