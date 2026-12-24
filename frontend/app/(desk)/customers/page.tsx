"use client";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { date, money } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, Dialog, Field, Notice, PageHead, Table } from "@/lib/ui";

export default function Parties() {
  const { can } = useSession();
  const [kind, setKind] = useState<"customer" | "supplier">("customer");
  const [find, setFind] = useState(useSearchParams().get("find") ?? "");
  const { data, error, reload } = useApi<any[]>(`/parties?kind=${kind}`);
  const [row, setRow] = useState<any>(null);
  const { run, busy, error: failed, clear } = useAction();
  const expired = (d: string | null) => !d || new Date(d) < new Date(new Date().toDateString());
  const credit = can("credit:write");
  async function save(f: any) {
    const body = {
      kind, code: row.code ?? f.code, name: f.name, phone: f.phone, gstin: f.gstin, licence_no: f.licence_no, licence_expiry: f.licence_expiry || null, status: f.status,
      payment_terms_days: Number(f.payment_terms_days ?? row.payment_terms_days ?? 30), credit_limit: f.credit_limit ?? row.credit_limit ?? "0",
    };
    if (await run(row.id ? `/parties/${row.id}` : "/parties", body, row.id ? "PUT" : "POST")) { setRow(null); await reload(); }
  }
  return (
    <>
      <PageHead title="Customers and suppliers">
        {can("parties:write") && <button className="primary" onClick={() => { clear(); setRow({}); }}>Add {kind}</button>}
      </PageHead>
      <div className="filters">
        <Field label="Show">{(p) => <select {...p} value={kind} onChange={(e) => setKind(e.target.value as any)}><option value="customer">Customers</option><option value="supplier">Suppliers</option></select>}</Field>
        <Field label="Find">{(p) => <input {...p} type="search" value={find} onChange={(e) => setFind(e.target.value)} />}</Field>
      </div>
      <Table label="Customers and suppliers" rows={data?.filter((c) => `${c.code} ${c.name}`.toLowerCase().includes(find.trim().toLowerCase()))} error={error} empty={find ? "Nobody matches." : `No ${kind}s yet.`} columns={[
        { head: "Code", cell: (c) => <span className="code">{c.code}</span> },
        { head: "Name", cell: (c) => <>{c.name} {c.status === "on_hold" && <Badge tone="bad">On hold</Badge>}</> },
        { head: "Drug licence", cell: (c) => (c.licence_no ? <span className="code">{c.licence_no}</span> : <Badge tone="bad">Missing</Badge>) },
        { head: "Expires", cell: (c) => (expired(c.licence_expiry) ? <Badge tone="bad">{date(c.licence_expiry)}</Badge> : date(c.licence_expiry)) },
        ...(kind === "customer" ? [
          { head: "Terms", num: true, cell: (c: any) => `${c.payment_terms_days} days` },
          { head: "Credit limit", num: true, cell: (c: any) => money(c.credit_limit) },
          ...(can("receivables:read") ? [{ head: "Outstanding", num: true, cell: (c: any) => money(c.outstanding) }] : []),
        ] : []),
        ...(can("parties:write") ? [{ head: "", cell: (c: any) => <button className="plain" onClick={() => { clear(); setRow(c); }}>Edit</button> }] : []),
      ]} />
      {row && (
        <Dialog title={row.id ? `Edit ${row.code}` : `Add ${kind}`} onClose={() => setRow(null)}>
          <form onSubmit={(e) => { e.preventDefault(); void save(Object.fromEntries(new FormData(e.currentTarget))); }}>
            <Notice>{failed?.message}</Notice>
            <div className="grid2">
              <Field label="Code">{(p) => <input {...p} name="code" required disabled={!!row.id} defaultValue={row.code} pattern="[A-Za-z0-9][A-Za-z0-9._\/\-]{0,39}" title="Letters, digits and . _ / - only" />}</Field>
              <Field label="Name">{(p) => <input {...p} name="name" required defaultValue={row.name} />}</Field>
              <Field label="Phone">{(p) => <input {...p} name="phone" type="tel" defaultValue={row.phone} />}</Field>
              <Field label="GSTIN">{(p) => <input {...p} name="gstin" defaultValue={row.gstin} />}</Field>
              <Field label="Drug licence number">{(p) => <input {...p} name="licence_no" defaultValue={row.licence_no} />}</Field>
              <Field label="Licence expiry">{(p) => <input {...p} name="licence_expiry" type="date" defaultValue={row.licence_expiry ?? ""} />}</Field>
              {kind === "customer" && <>
                <Field label="Payment terms (days)" hint={credit ? undefined : "Only the owner can change this."}>{(p) => <input {...p} name="payment_terms_days" type="number" min={0} max={365} step={1} required disabled={!credit} defaultValue={row.payment_terms_days ?? 30} />}</Field>
                <Field label="Credit limit (₹)" hint={credit ? undefined : "Only the owner can change this."}>{(p) => <input {...p} name="credit_limit" type="number" min={0} step="0.01" required disabled={!credit} defaultValue={row.credit_limit ?? "0"} />}</Field>
              </>}
              <Field label="Status">{(p) => <select {...p} name="status" defaultValue={row.status ?? "active"}><option value="active">Active</option><option value="on_hold">On hold</option></select>}</Field>
            </div>
            <div><button className="primary" disabled={busy}>Save {kind}</button></div>
          </form>
        </Dialog>
      )}
    </>
  );
}
