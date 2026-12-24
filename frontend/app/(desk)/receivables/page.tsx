"use client";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { date, money, words } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, Dialog, Field, Notice, PageHead, Table } from "@/lib/ui";

export default function Receivables() {
  const { can } = useSession();
  const [status, setStatus] = useState("");
  const [find, setFind] = useState(useSearchParams().get("find") ?? "");
  const { data, error, reload } = useApi<any[]>(`/invoices${status ? `?status=${status}` : ""}`);
  const customers = useApi<any[]>("/parties?kind=customer");
  const orders = useApi<any[]>("/orders?state=dispatched");
  const [open, setOpen] = useState<any>(null);
  const [customer, setCustomer] = useState("");
  const { run, busy, error: failed, clear } = useAction();
  const save = async (path: string, body: unknown) => { if (await run(path, body)) { setOpen(null); await reload(); } };
  const code = customers.data?.find((c) => c.id === customer)?.code;
  return (
    <>
      <PageHead title="Receivables">
        <a className="button" href="/api/exports/receivables.csv">Export CSV</a>
        {can("receivables:write") && <button className="primary" onClick={() => { clear(); setCustomer(""); setOpen("invoice"); }}>Record invoice</button>}
      </PageHead>
      <div className="filters">
        <Field label="Status">{(p) => <select {...p} value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option><option value="overdue">Overdue</option><option value="open">Not yet due</option><option value="paid">Paid</option></select>}</Field>
        <Field label="Find">{(p) => <input {...p} type="search" value={find} onChange={(e) => setFind(e.target.value)} />}</Field>
      </div>
      <Table label="Invoices" rows={data?.filter((i) => `${i.invoice_no} ${i.customer_code} ${i.customer}`.toLowerCase().includes(find.trim().toLowerCase()))} error={error} empty="No invoices match." columns={[
        { head: "Invoice", cell: (i) => <span className="code">{i.invoice_no}</span> },
        { head: "Customer", cell: (i) => i.customer },
        { head: "Issued", cell: (i) => date(i.invoice_date) },
        { head: "Due", cell: (i) => date(i.due_date) },
        { head: "Status", cell: (i) => <Badge tone={i.status === "overdue" ? "bad" : i.status === "paid" ? "good" : "neutral"}>{i.status === "open" ? "Not yet due" : words(i.status)}</Badge> },
        { head: "Amount", num: true, cell: (i) => money(i.amount) },
        { head: "Outstanding", num: true, cell: (i) => money(i.outstanding) },
        ...(can("receivables:write") ? [{ head: "", cell: (i: any) => (i.status !== "paid" ? <button className="plain" onClick={() => { clear(); setOpen(i); }}>Record payment</button> : null) }] : []),
      ]} />
      {open === "invoice" && (
        <Dialog title="Record invoice" onClose={() => setOpen(null)}>
          <form onSubmit={(e) => { e.preventDefault(); const f: any = Object.fromEntries(new FormData(e.currentTarget)); void save("/invoices", { ...f, due_date: f.due_date || null, order_id: f.order_id || null }); }}>
            <Notice>{failed?.message}</Notice>
            <Field label="Customer">{(p) => <select {...p} name="customer_id" required value={customer} onChange={(e) => setCustomer(e.target.value)}><option value="">Choose a customer</option>{customers.data?.map((c) => <option key={c.id} value={c.id}>{c.code}, {c.name}</option>)}</select>}</Field>
            <div className="grid2">
              <Field label="Invoice number">{(p) => <input {...p} name="invoice_no" required pattern="[A-Za-z0-9][A-Za-z0-9._\/\-]{0,39}" title="Letters, digits and . _ / - only" />}</Field>
              <Field label="Amount with GST (₹)">{(p) => <input {...p} name="amount" type="number" min="0.01" step="0.01" required />}</Field>
              <Field label="Invoice date">{(p) => <input {...p} name="invoice_date" type="date" required />}</Field>
              <Field label="Due date (optional)" hint="Left empty, the customer's payment terms set it.">{(p) => <input {...p} name="due_date" type="date" />}</Field>
            </div>
            <Field label="Dispatched order (optional)" hint="Linking it stops the order counting twice towards the credit limit.">{(p) => <select {...p} name="order_id"><option value="">None</option>{orders.data?.filter((o) => o.customer_code === code).map((o) => <option key={o.id} value={o.id}>{o.order_no}</option>)}</select>}</Field>
            <div><button className="primary" disabled={busy}>Record invoice</button></div>
          </form>
        </Dialog>
      )}
      {open?.id && (
        <Dialog title={`Payment for ${open.invoice_no}`} onClose={() => setOpen(null)}>
          <form onSubmit={(e) => { e.preventDefault(); void save(`/invoices/${open.id}/entries`, Object.fromEntries(new FormData(e.currentTarget))); }}>
            <Notice>{failed?.message}</Notice>
            <Field label="Type">{(p) => <select {...p} name="kind"><option value="payment">Payment</option><option value="credit_note">Credit note</option></select>}</Field>
            <Field label="Amount (₹)" hint={`${money(open.outstanding)} is outstanding.`}>{(p) => <input {...p} name="amount" type="number" min="0.01" step="0.01" max={open.outstanding} required defaultValue={open.outstanding} />}</Field>
            <Field label="Reference">{(p) => <input {...p} name="reference" maxLength={100} placeholder="Bank reference" />}</Field>
            <div><button className="primary" disabled={busy}>Record</button></div>
          </form>
        </Dialog>
      )}
    </>
  );
}
