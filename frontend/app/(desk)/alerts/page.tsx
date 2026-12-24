"use client";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useApi } from "@/lib/api";
import { date, words } from "@/lib/format";
import { Badge, Field, PageHead, Table } from "@/lib/ui";

const TYPES: Record<string, string> = { near_expiry: "Near expiry", low_stock: "Low stock", overdue: "Overdue", licence: "Licence" };
const BAD = ["expired", "missing", "out", "overdue"];

export default function Alerts() {
  const [type, setType] = useState(useSearchParams().get("type") ?? "");
  const [status, setStatus] = useState("");
  const [before, setBefore] = useState("");
  const query = new URLSearchParams(Object.entries({ type, status, before }).filter(([, v]) => v));
  const { data, error } = useApi<any[]>(`/alerts?${query}`);
  return (
    <>
      <PageHead title="Alerts" />
      <div className="filters">
        <Field label="Type">{(p) => <select {...p} value={type} onChange={(e) => setType(e.target.value)}><option value="">All</option>{Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>}</Field>
        <Field label="Status">{(p) => <select {...p} value={status} onChange={(e) => setStatus(e.target.value)}><option value="">All</option>{["expired", "expiring", "missing", "low", "out", "overdue"].map((s) => <option key={s} value={s}>{words(s)}</option>)}</select>}</Field>
        <Field label="Dated up to">{(p) => <input {...p} type="date" value={before} onChange={(e) => setBefore(e.target.value)} />}</Field>
      </div>
      <Table label="Alerts" rows={data} error={error} empty="No alerts match." columns={[
        { head: "Type", cell: (a) => TYPES[a.type] },
        { head: "Status", cell: (a) => <Badge tone={BAD.includes(a.status) ? "bad" : "warn"}>{words(a.status)}</Badge> },
        { head: "What", cell: (a) => <span className="code">{a.subject}</span> },
        { head: "Detail", cell: (a) => a.detail },
        { head: "Date", cell: (a) => date(a.date) },
      ]} />
    </>
  );
}
