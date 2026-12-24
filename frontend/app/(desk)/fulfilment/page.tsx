"use client";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { date, number } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Dialog, Field, Notice, PageHead, StateBadge, Table } from "@/lib/ui";

export default function Fulfilment() {
  const { can } = useSession();
  const { data, error, reload } = useApi<any[]>("/fulfilment", 10000);
  const { run, busy, error: failed, clear } = useAction();
  const [problem, setProblem] = useState<any>(null);
  const [reason, setReason] = useState("");
  const act = async (path: string, body?: unknown) => { const ok = await run(path, body); await reload(); return ok; };
  return (
    <>
      <PageHead title="Picking" />
      {!problem && <Notice>{failed?.message}</Notice>}
      {error && <Notice>{error}</Notice>}
      {data?.length === 0 && <p className="empty">Nothing to pick. Approved orders appear here.</p>}
      {data?.map((o) => (
        <section className="panel" key={o.id}>
          <div className="page-head">
            <h2><span className="code">{o.order_no}</span> {o.customer} <StateBadge state={o.state} /></h2>
            {can("fulfil:write") && <div className="actions">
              {o.state === "reserved" && <button className="primary" disabled={busy} onClick={() => act(`/fulfilment/${o.id}/pick`)}>Start picking</button>}
              {o.state === "picking" && <button className="primary" disabled={busy} onClick={() => act(`/fulfilment/${o.id}/dispatch`)}>Mark dispatched</button>}
              <button onClick={() => { clear(); setReason(""); setProblem(o); }}>Report a problem</button>
            </div>}
          </div>
          <Table label={`Batches for ${o.order_no}`} rows={o.picks} empty="No batches." columns={[
            { head: "SKU", cell: (p: any) => <span className="code">{p.sku}</span> },
            { head: "Product", cell: (p: any) => `${p.name} ${p.strength}` },
            { head: "Batch", cell: (p: any) => <span className="code">{p.batch_no}</span> },
            { head: "Expires", cell: (p: any) => date(p.expiry) },
            { head: "Pick", num: true, cell: (p: any) => <b>{number(p.qty)} {p.unit}s</b> },
          ]} />
        </section>
      ))}
      {problem && (
        <Dialog title={`Problem with ${problem.order_no}`} onClose={() => setProblem(null)}>
          <form onSubmit={async (e) => { e.preventDefault(); if (await act(`/fulfilment/${problem.id}/problem`, { reason })) setProblem(null); }}>
            <Notice>{failed?.message}</Notice>
            <Field label="What went wrong?" hint="Operations sees this. The stock stays reserved until they decide.">{(p) => <textarea {...p} required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />}</Field>
            <div><button className="primary" disabled={busy}>Report problem</button></div>
          </form>
        </Dialog>
      )}
    </>
  );
}
