"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { str, type Row } from "../../lib/data";

const sections = [
  ["summary", "Outcome and summary"],
  ["story", "Function story"],
  ["changes", "Test changes"],
  ["mutants", "Mutants"],
  ["suggestions", "Model suggestions"],
];

export function FunctionPicker({
  runId,
  functionId,
  functions,
}: {
  runId: string;
  functionId: string;
  functions: Row[];
}) {
  const router = useRouter();
  const [search, setSearch] = useState("");
  const available = functions.some((row) => row.function_id === functionId)
    ? functions
    : [{ function_id: functionId }, ...functions];
  const options = available.filter(
    (row) =>
      str(row.function_id).toLowerCase().includes(search.toLowerCase()) ||
      row.function_id === functionId,
  );
  return (
    <div className="function-picker">
      {functions.length > 8 ? (
        <label>
          Find function
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search function or file"
          />
        </label>
      ) : null}
      <label>
        Function picker
        <select
          aria-label="Function picker"
          value={functionId}
          onChange={(event) =>
            router.push(
              `/runs/${encodeURIComponent(runId)}/functions/${encodeURIComponent(event.target.value)}`,
            )
          }
        >
          {options.map((row) => (
            <option key={str(row.function_id)} value={str(row.function_id)}>
              {str(row.function_id).split("::").reverse().join(" · ")}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}

export function SectionNavigation({ storageKey }: { storageKey: string }) {
  const ref = useRef<HTMLSelectElement>(null);
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(storageKey);
      if (ref.current && sections.some(([id]) => id === saved))
        ref.current.value = saved!;
    } catch {
      /* Native selection remains available without persistence. */
    }
  }, [storageKey]);
  function jump(section: string) {
    const node = document.getElementById(`function-${section}`);
    if (!node) return;
    if (node instanceof HTMLDetailsElement) node.open = true;
    const focus = node.querySelector<HTMLElement>("summary, h2");
    if (focus) {
      if (focus.tagName !== "SUMMARY") focus.tabIndex = -1;
      focus.focus({ preventScroll: true });
    }
    node.scrollIntoView({ block: "start", behavior: "instant" });
    try {
      sessionStorage.setItem(storageKey, section);
    } catch {
      /* Optional persistence. */
    }
  }
  return (
    <div className="section-navigation">
      <p className="muted">Explore the recorded execution</p>
      <label>
        Page section
        <select
          ref={ref}
          aria-label="Page section"
          defaultValue="summary"
          onChange={(event) => jump(event.target.value)}
        >
          {sections.map(([id, title]) => (
            <option key={id} value={id}>
              {title}
            </option>
          ))}
        </select>
      </label>
    </div>
  );
}
