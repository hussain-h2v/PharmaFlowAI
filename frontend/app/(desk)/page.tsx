"use client";
import Link from "next/link";
import { useApi } from "@/lib/api";
import { money, number } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Notice, PageHead } from "@/lib/ui";

const ALERTS: Record<string, string> = { near_expiry: "Batches near expiry", low_stock: "Products low on stock", overdue: "Overdue invoices", licence: "Licences to renew" };

export default function Today() {
  const { can } = useSession();
  const { data, error } = useApi("/dashboard", 30000);
  if (error) return <Notice>{error}</Notice>;
  if (!data) return <p className="quiet">Loading…</p>;
  const orders = data.orders ?? {};
  const stuck = (orders.manual_review ?? 0) + (orders.exception ?? 0);
  return (
    <>
      <PageHead title="Today">{can("orders:write") && <Link className="button primary" href="/orders/new">New order</Link>}</PageHead>
      {can("orders:read") && (
        <section className="stats" aria-label="Orders">
          <Link className="stat" href="/approvals"><b>{number(orders.awaiting_approval ?? 0)}</b>Orders need approval</Link>
          <Link className="stat" href="/approvals"><b>{number(stuck)}</b>Orders blocked or stuck</Link>
          <Link className="stat" href="/orders"><b>{number((orders.reserved ?? 0) + (orders.picking ?? 0))}</b>Orders reserved or picking</Link>
          {data.receivables && <Link className="stat" href="/receivables"><b>{money(data.receivables.overdue)}</b>Overdue of {money(data.receivables.outstanding)}</Link>}
        </section>
      )}
      {!can("orders:read") && can("fulfil:read") && (
        <section className="stats" aria-label="Picking">
          <Link className="stat" href="/fulfilment"><b>{number(orders.reserved ?? 0)}</b>Ready to pick</Link>
          <Link className="stat" href="/fulfilment"><b>{number(orders.picking ?? 0)}</b>Being picked</Link>
        </section>
      )}
      <section className="panel">
        <h2>Needs attention</h2>
        {Object.keys(data.alerts).length === 0 && <p className="quiet">No stock, licence or payment alerts.</p>}
        <div className="stats">
          {Object.entries(data.alerts).map(([type, count]) => (
            <Link key={type} className="stat" href={`/alerts?type=${type}`}><b>{number(count as number)}</b>{ALERTS[type]}</Link>
          ))}
        </div>
      </section>
      {data.agents && (
        <section className="panel">
          <h2>Agents, last 30 days</h2>
          <p>
            {data.agents.runs === 0 ? "No runs yet." : <>
              {number(data.agents.runs)} runs, {number(data.agents.failed)} failed.
              {data.agents.median_seconds != null && <> Half finished within {Number(data.agents.median_seconds).toFixed(1)} seconds.</>}
              {" "}{number(data.agents.tokens)} model tokens used.</>}
          </p>
        </section>
      )}
    </>
  );
}
