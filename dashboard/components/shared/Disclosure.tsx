"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";

export default function Disclosure({
  section,
  title,
  storageKey,
  children,
  defaultOpen = false,
  nested = false,
}: {
  section: string;
  title: string;
  storageKey: string;
  children: ReactNode;
  defaultOpen?: boolean;
  nested?: boolean;
}) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    try {
      const saved = sessionStorage.getItem(storageKey);
      if (saved !== null) node.open = saved === "open";
    } catch {
      /* Native disclosure remains usable when storage is unavailable. */
    }
    const save = () => {
      try {
        sessionStorage.setItem(storageKey, node.open ? "open" : "closed");
      } catch {
        /* Persistence is optional. */
      }
    };
    node.addEventListener("toggle", save);
    return () => node.removeEventListener("toggle", save);
  }, [storageKey]);
  return (
    <details
      ref={ref}
      id={`function-${section}`}
      className={`disclosure ${nested ? "nested-disclosure" : "card"}`}
      data-disclosure
      data-section={section}
      open={defaultOpen}
    >
      <summary aria-controls={`function-${section}-content`}>
        <h2>{title}</h2>
        <ChevronDown size={20} aria-hidden="true" />
      </summary>
      <div id={`function-${section}-content`} className="disclosure-content">
        {children}
      </div>
    </details>
  );
}
