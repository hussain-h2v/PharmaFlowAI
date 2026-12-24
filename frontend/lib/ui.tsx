"use client";
import { useEffect, useId, useRef, type ReactNode } from "react";
import { STATES, type Tone } from "./format";

export function Badge({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`badge ${tone}`}>{children}</span>;
}

export function StateBadge({ state }: { state: string }) {
  const known = STATES[state] ?? { label: state, tone: "neutral" as Tone };
  return <Badge tone={known.tone}>{known.label}</Badge>;
}

export function PageHead({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <h1>{title}</h1>
      <div className="actions">{children}</div>
    </header>
  );
}

export function Notice({ tone = "bad", children }: { tone?: Tone; children: ReactNode }) {
  return children ? <p className={`notice ${tone}`} role={tone === "bad" ? "alert" : "status"}>{children}</p> : null;
}

export type Column<T> = { head: string; cell: (row: T) => ReactNode; num?: boolean };

export function Table<T extends { id?: string | number }>({ rows, columns, empty, error, label }: {
  rows: T[] | null | undefined; columns: Column<T>[]; empty: string; error?: string; label: string;
}) {
  if (error) return <Notice>{error}</Notice>;
  if (!rows) return <p className="quiet">Loading…</p>;
  if (!rows.length) return <p className="empty">{empty}</p>;
  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead><tr>{columns.map((c) => <th key={c.head} className={c.num ? "num" : ""}>{c.head}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={row.id ?? i}>{columns.map((c) => <td key={c.head} className={c.num ? "num" : ""}>{c.cell(row)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: (props: { id: string; "aria-describedby"?: string }) => ReactNode }) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({ id, "aria-describedby": hint ? `${id}-hint` : undefined })}
      {hint && <small id={`${id}-hint`}>{hint}</small>}
    </div>
  );
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    if (!dialog.open) dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} aria-label={title} onCancel={(e) => { e.preventDefault(); onClose(); }}>
      <header><h2>{title}</h2><button type="button" className="plain" onClick={onClose}>Close</button></header>
      {children}
    </dialog>
  );
}
