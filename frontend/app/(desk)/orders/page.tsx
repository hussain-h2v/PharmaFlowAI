"use client";
import Link from "next/link";
import { useState } from "react";
import { useApi } from "@/lib/api";
import { number, STATES, time } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Field, PageHead, StateBadge, Table } from "@/lib/ui";

export default function Orders() {
  const { can } = useSession();
  const [state, setState] = useState("");
  const { data, error } = useApi<any[]>(`/orders${state ? `?state=${state}` : ""}`, 10000);
  return (
    <>
      <PageHead title="Orders">
        <a className="button" href="/api/exports/orders.csv">Export CSV</a>
        {can("orders:write") && <Link className="button primary" href="/orders/new">New order</Link>}
      </PageHead>
      <div className="filters">
        <Field label="Status">{(p) => (
          <select {...p} value={state} onChange={(e) => setState(e.target.value)}>
            <option value="">All</option>
            {Object.entries(STATES).map(([key, s]) => <option key={key} value={key}>{s.label}</option>)}
          </select>
        )}</Field>
      </div>
      <Table label="Orders" rows={data} error={error} empty={state ? "No orders have this status." : "No orders yet. Enter the first one with New order."} columns={[
        { head: "Order", cell: (o) => <Link className="code" href={`/orders/${o.id}`}>{o.order_no}</Link> },
        { head: "Customer", cell: (o) => o.customer },
        { head: "Status", cell: (o) => <StateBadge state={o.state} /> },
        { head: "Ordered", num: true, cell: (o) => number(o.requested) },
        { head: "Reserved", num: true, cell: (o) => number(o.allocated) },
        { head: "Entered", cell: (o) => time(o.created_at) },
        { head: "By", cell: (o) => o.created_by },
      ]} />
    </>
  );
}
