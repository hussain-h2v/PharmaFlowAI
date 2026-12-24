"use client";
import Link from "next/link";
import { useApi } from "@/lib/api";
import { flagLabel, number, time, words } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, PageHead, StateBadge, Table } from "@/lib/ui";

export default function Approvals() {
  const { role } = useSession();
  const waiting = useApi<any[]>("/orders?state=awaiting_approval", 5000);
  const stuck = useApi<any[]>("/exceptions", 5000);
  const flags = (o: any) => <span className="row">{[...new Set<string>(o.flags)].map((f) => <Badge key={f} tone="warn">{flagLabel(f)}</Badge>)}{!o.flags.length && <span className="quiet">None</span>}</span>;
  const mine = waiting.data && [...waiting.data].sort((x, y) => Number(y.required_roles.includes(role)) - Number(x.required_roles.includes(role)));
  return (
    <>
      <PageHead title="Approvals" />
      <Table label="Orders needing approval" rows={mine} error={waiting.error} empty="Nothing is waiting for approval." columns={[
        { head: "Order", cell: (o) => <Link className="code" href={`/orders/${o.id}`}>{o.order_no}</Link> },
        { head: "Customer", cell: (o) => o.customer },
        { head: "Proposal", cell: (o) => (o.action === "reserve_partial" ? "Fill part" : "Fill in full") },
        { head: "Exceptions", cell: flags },
        { head: "Units", num: true, cell: (o) => number(o.requested) },
        { head: "Who can approve", cell: (o) => (o.required_roles.includes(role) ? <b>You</b> : o.required_roles.map(words).join(", ")) },
        { head: "Expires", cell: (o) => time(o.expires_at) },
      ]} />
      <h2>Blocked or stuck</h2>
      <Table label="Blocked orders" rows={stuck.data} error={stuck.error} empty="No blocked orders, pick problems or failed checks." columns={[
        { head: "Order", cell: (o) => <Link className="code" href={`/orders/${o.id}`}>{o.order_no}</Link> },
        { head: "Customer", cell: (o) => o.customer },
        { head: "Status", cell: (o) => (o.run_status === "failed" && o.state === "pending_review" ? <Badge tone="bad">Check failed</Badge> : <StateBadge state={o.state} />) },
        { head: "Why", cell: (o) => o.exception_reason || (o.flags.length ? flags(o) : "The agents could not finish. Use the rules check.") },
        { head: "Entered", cell: (o) => time(o.created_at) },
      ]} />
    </>
  );
}
