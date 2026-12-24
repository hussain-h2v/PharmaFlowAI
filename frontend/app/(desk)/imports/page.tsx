"use client";
import { useRef, useState } from "react";
import { api, ApiError, useApi } from "@/lib/api";
import { number, time, words } from "@/lib/format";
import { Badge, Field, Notice, PageHead, Table } from "@/lib/ui";

export default function Imports() {
  const history = useApi<any[]>("/imports");
  const form = useRef<HTMLFormElement>(null);
  const [preview, setPreview] = useState<any>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const reset = () => { setPreview(null); setError(null); setMapping({}); };
  async function send(commit: boolean) {
    if (!form.current!.reportValidity()) return;
    const body = new FormData(form.current!);
    body.set("commit", String(commit));
    if (Object.keys(mapping).length) body.set("mapping", JSON.stringify({ ...error?.details.mapping, ...mapping }));
    setBusy(true);
    try {
      const result = await api("/imports", { body });
      setPreview(result);
      setMapping(result.mapping);
      setError(null);
      if (commit) await history.reload();
    } catch (e) {
      setError(e as ApiError);
      setPreview(null);
    } finally {
      setBusy(false);
    }
  }
  const choose = error?.code === "bad_mapping" && error.details.fields;
  return (
    <>
      <PageHead title="Import" />
      <form ref={form} className="panel" onSubmit={(e) => { e.preventDefault(); void send(false); }}>
        <p>Bring in a CSV from your billing system or ERP. Nothing is written back to it. Import products and customers before batches and invoices.</p>
        <div className="grid2">
          <Field label="What is in the file?">{(p) => <select {...p} name="entity" onChange={reset}><option value="products">Products</option><option value="customers">Customers</option><option value="batches">Batches and opening stock</option><option value="invoices">Invoices</option></select>}</Field>
          <Field label="Where is it from?" hint="Column choices are remembered for each source.">{(p) => <input {...p} name="source_system" required maxLength={60} placeholder="Tally" onChange={reset} />}</Field>
        </div>
        <Field label="CSV file">{(p) => <input {...p} name="file" type="file" accept=".csv,text/csv" required onChange={reset} />}</Field>
        <Notice>{error?.message}</Notice>
        {choose && (
          <div className="grid2">
            {Object.entries(choose as Record<string, boolean>).map(([field, required]) => (
              <Field key={field} label={`${words(field)}${required ? "" : " (optional)"}`}>{(p) => (
                <select {...p} required={required} value={mapping[field] ?? error!.details.mapping[field] ?? ""} onChange={(e) => setMapping({ ...mapping, [field]: e.target.value })}>
                  <option value="">No column</option>{error!.details.headers.map((h: string) => <option key={h}>{h}</option>)}
                </select>
              )}</Field>
            ))}
          </div>
        )}
        <div><button className={preview ? "" : "primary"} disabled={busy}>{busy ? "Checking…" : "Check the file"}</button></div>
      </form>
      {preview && (
        <section className="panel">
          <h2>{preview.committed ? "Import finished" : "Nothing is saved yet"}</h2>
          <p>{number(preview.rows)} rows: {number(preview.created)} new, {number(preview.updated)} updated, {number(preview.unchanged)} unchanged, {number(preview.errors.length)} with errors.</p>
          {preview.errors.length > 0 && <Table label="Errors" rows={preview.errors as any[]} empty="" columns={[{ head: "Row", num: true, cell: (e) => e.row }, { head: "Column", cell: (e) => e.column }, { head: "Problem, row skipped", cell: (e) => e.reason }]} />}
          {preview.conflicts.length > 0 && <Table label="Conflicts" rows={preview.conflicts as any[]} empty="" columns={[{ head: "Row", num: true, cell: (e) => e.row }, { head: "Differs from PharmaFlow, not changed", cell: (e) => e.reason }]} />}
          {!preview.committed && <div><button className="primary" disabled={busy || preview.created + preview.updated === 0} onClick={() => send(true)}>Import {number(preview.created + preview.updated)} rows</button></div>}
        </section>
      )}
      <h2>Past imports</h2>
      <Table label="Past imports" rows={history.data} error={history.error} empty="Nothing imported yet." columns={[
        { head: "When", cell: (r) => time(r.created_at) }, { head: "Source", cell: (r) => r.source_system }, { head: "Type", cell: (r) => words(r.entity) },
        { head: "File", cell: (r) => r.filename }, { head: "New", num: true, cell: (r) => number(r.result.created) }, { head: "Updated", num: true, cell: (r) => number(r.result.updated) },
        { head: "Errors", num: true, cell: (r) => (r.errors ? <Badge tone="bad">{number(r.errors)}</Badge> : 0) }, { head: "Conflicts", num: true, cell: (r) => (r.conflicts ? <Badge tone="warn">{number(r.conflicts)}</Badge> : 0) },
      ]} />
    </>
  );
}
