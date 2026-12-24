"use client";
import { useEffect, useState } from "react";
import { api, useApi } from "@/lib/api";
import { actionLabel, time, words } from "@/lib/format";
import { PageHead, Table } from "@/lib/ui";

export default function Audit() {
  const { data, error } = useApi<any[]>("/audit");
  const [rows, setRows] = useState<any[] | null>(null);
  const [more, setMore] = useState(false);
  useEffect(() => { if (data) { setRows(data); setMore(data.length === 100); } }, [data]);
  async function older() {
    const next = await api<any[]>(`/audit?before=${rows![rows!.length - 1].id}`);
    setRows([...rows!, ...next]);
    setMore(next.length === 100);
  }
  return (
    <>
      <PageHead title="Audit trail" />
      <Table label="Audit trail" rows={rows} error={error} empty="No events yet." columns={[
        { head: "When", cell: (e) => time(e.created_at) },
        { head: "Who", cell: (e) => <>{e.actor_label}<br /><small>{words(e.actor_type)}</small></> },
        { head: "What", cell: (e) => actionLabel(e.action) },
        { head: "Change", cell: (e) => <details><summary>Before and after</summary><pre>{JSON.stringify({ before: e.before, after: e.after }, null, 1)}</pre></details> },
        { head: "Correlation", cell: (e) => <span className="code">{e.correlation_id.slice(0, 8)}</span> },
      ]} />
      {more && <div><button onClick={older}>Show older events</button></div>}
    </>
  );
}
