"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { useAction, useApi } from "@/lib/api";
import { actionLabel, date, flagLabel, money, number, time, words } from "@/lib/format";
import { useSession } from "@/lib/session";
import { Badge, Field, Notice, PageHead, StateBadge } from "@/lib/ui";

const PAGES: Record<string, string> = { batch: "/stock", product: "/stock", party: "/customers", invoice: "/receivables" };
const TONE = { block: "bad", exception: "warn", notice: "neutral" } as const;

function Evidence({ refs }: { refs: any[] }) {
  return refs.length ? (
    <div className="evidence">
      {refs.map((r) => <Link key={r.type + r.id} className="code" href={`${PAGES[r.type]}?find=${encodeURIComponent(r.label)}`}>{r.label}</Link>)}
    </div>
  ) : null;
}

function LineFill({ line, near, editable, qty, onQty }: { line: any; near: Set<string>; editable: boolean; qty: string; onQty: (v: string) => void }) {
  return (
    <div className="line">
      <div className="line-head">
        <span><span className="code">{line.sku}</span> {line.name} {line.strength}</span>
        <span className="row">
          <span className="quiet">{number(line.requested)} ordered, reserve</span>
          {editable ? <input type="number" min={0} max={line.proposed} step={1} value={qty} onChange={(e) => onQty(e.target.value)} aria-label={`Quantity of ${line.sku} to reserve`} />
            : <b>{number(line.proposed)}</b>}
        </span>
      </div>
      <div className="bar">
        {line.allocations.map((a: any) => (
          <span key={a.batch_id} className={near.has(a.batch_no) ? "near" : ""} style={{ flex: a.qty }} title={`${a.qty} from ${a.batch_no}, expires ${date(a.expiry)}`}>
            <b>{number(a.qty)} from {a.batch_no}</b>expires {date(a.expiry)}
          </span>
        ))}
        {line.short > 0 && <span className="short" style={{ flex: line.short }}><b>{number(line.short)} short</b>not in stock</span>}
      </div>
      {line.excluded_batches.length > 0 && (
        <small>Not used: {line.excluded_batches.map((b: any) => `${b.batch_no} (${number(b.available)}, ${words(b.reason).toLowerCase()})`).join(", ")}</small>
      )}
    </div>
  );
}

export default function OrderPage() {
  const { id } = useParams<{ id: string }>();
  const { can, role, id: me } = useSession();
  const [waiting, setWaiting] = useState(true);
  const { data: order, error, reload } = useApi<any>(`/orders/${id}`, waiting ? 1500 : 0);
  const { run, busy, error: failed, clear } = useAction();
  const [reason, setReason] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [asking, setAsking] = useState<"" | "cancel">("");
  const rec = order?.recommendations[0];
  const runStatus = order?.runs[0]?.status;

  useEffect(() => {
    if (order) setWaiting(order.state === "pending_review" && runStatus !== "failed");
  }, [order, runStatus]);
  useEffect(() => { setEdits({}); }, [rec?.id]);

  if (error && !order) return <Notice>{error}</Notice>;
  if (!order) return <p className="quiet">Loading…</p>;

  const act = async (path: string, body?: unknown) => {
    const done = await run(path, body);
    await reload();
    if (done) { setReason(""); setAsking(""); }
    return done;
  };
  const open = rec?.status === "open" && ["awaiting_approval", "manual_review"].includes(order.state);
  const a = rec?.assessment;
  const near = new Set<string>(a?.flags.filter((f: any) => f.code === "near_expiry").map((f: any) => f.facts.batch_no));
  const exceptions = a?.flags.filter((f: any) => f.severity === "exception") ?? [];
  const blocked = rec?.action === "manual_review";
  const mayApprove = open && !blocked && can("approvals:decide") && a.required_roles.includes(role);
  const ownException = mayApprove && exceptions.length > 0 && order.created_by === me;
  const quantities = Object.fromEntries(Object.entries(edits).filter(([, v]) => v !== "").map(([k, v]) => [k, Number(v)]));
  const reviewable = ["pending_review", "awaiting_approval", "manual_review"].includes(order.state);

  return (
    <>
      <PageHead title={<>{order.order_no} <StateBadge state={order.state} /></>}>
        {reviewable && (can("orders:write") || can("approvals:decide")) && (
          <button disabled={busy} onClick={() => act(`/orders/${id}/review`, { mode: "agents" })}>Check again</button>
        )}
        {order.state === "exception" && can("orders:write") && (
          <button className="primary" disabled={busy} onClick={() => act(`/orders/${id}/reopen`)}>Return stock and check again</button>
        )}
        {[...(reviewable ? [order.state] : []), "reserved", "exception"].includes(order.state) && can("orders:write") && (
          <button className="danger" onClick={() => setAsking(asking ? "" : "cancel")}>Cancel order</button>
        )}
      </PageHead>
      <p className="quiet">{order.customer} (<span className="code">{order.customer_code}</span>). Entered by {order.created_by_name}, {time(order.created_at)}.</p>
      {failed && <Notice tone={failed.code === "stale" ? "warn" : "bad"}>{failed.message}</Notice>}
      {order.exception_reason && <Notice>Pick problem: {order.exception_reason}</Notice>}
      {asking === "cancel" && (
        <form className="panel" onSubmit={(e) => { e.preventDefault(); void act(`/orders/${id}/cancel`, { reason }); }}>
          <Field label="Why is it cancelled?">{(p) => <input {...p} required minLength={3} value={reason} onChange={(e) => setReason(e.target.value)} />}</Field>
          <div className="row"><button className="danger" disabled={busy}>Cancel this order</button><button type="button" onClick={() => setAsking("")}>Keep it</button></div>
        </form>
      )}
      {order.state === "pending_review" && (
        <section className="panel">
          <h2>{runStatus === "failed" ? "The agents could not finish" : "The agents are checking stock, licence and credit"}</h2>
          <p className="quiet">{runStatus === "failed" ? "You can still carry on. The rules check gives the same stock and credit results without them."
            : "This usually takes a few seconds. If they are offline, use the rules check instead."}</p>
          <div><button disabled={busy} onClick={() => act(`/orders/${id}/review`, { mode: "rules" })}>Use the rules check</button></div>
        </section>
      )}
      {!rec && order.state !== "pending_review" && <p className="empty">This order closed before a recommendation was made.</p>}
      {rec && order.state !== "pending_review" && (
        <div className="review">
          <div>
            <section className="panel">
              <h2>{open ? "Recommendation" : "Recommendation at the time"}</h2>
              <p className="lede">{rec.summary}</p>
              <small>
                Prepared by the {rec.source === "agent" ? "agents" : "rules check"} on {time(rec.created_at)}, policy version {rec.policy_version}.
                {rec.summary_source === "model" && " An AI model worded this summary. Its numbers were checked against the records."}
              </small>
              {a.lines.map((line: any) => (
                <LineFill key={line.line_id} line={line} near={near} editable={mayApprove && !ownException && line.proposed > 0}
                  qty={edits[line.line_id] ?? String(line.proposed)} onQty={(v) => { clear(); setEdits({ ...edits, [line.line_id]: v }); }} />
              ))}
            </section>
            {a.flags.length > 0 && (
              <section className="panel">
                <h2>What to weigh up</h2>
                <ul className="flags">
                  {a.flags.map((f: any, i: number) => (
                    <li key={i}><div><Badge tone={TONE[f.severity as keyof typeof TONE]}>{flagLabel(f.code)}</Badge></div><div>{f.message}<Evidence refs={f.evidence} /></div></li>
                  ))}
                </ul>
              </section>
            )}
            {order.note && <section className="panel"><h2>Note on the order</h2><p>{order.note}</p></section>}
            <section className="panel">
              <details>
                <summary>What each agent found</summary>
                <div className="findings">
                  {rec.findings.map((f: any) => (
                    <div key={f.agent}>
                      <h3>{words(f.agent)} agent <Badge>{words(f.confidence)} confidence</Badge></h3>
                      <p>{f.headline}</p>
                      {f.uncertainties.map((u: string) => <p key={u} className="quiet">Unsure: {u}</p>)}
                      <Evidence refs={f.evidence} />
                    </div>
                  ))}
                </div>
              </details>
              <details>
                <summary>Agent run trace</summary>
                {order.runs.length === 0 && <p className="quiet">No agent runs.</p>}
                {order.runs.map((r: any) => (
                  <div key={r.id}>
                    <p><span className="code">{r.id}</span> {words(r.status)}, attempt {r.attempts}{r.model_version && `, ${r.model_version}, ${number(r.tokens_in + r.tokens_out)} tokens`}{r.error && `, ${words(r.error)}`}</p>
                    <pre>{r.tool_calls.map((c: any) => `${c.agent.padEnd(11)}${c.tool.padEnd(24)}${c.outcome}  ${c.latency_ms} ms`).join("\n")}</pre>
                  </div>
                ))}
              </details>
            </section>
          </div>
          <div className="decision">
            <section className="panel">
              {open ? (
                <>
                  <h2>{blocked ? "Cannot be approved yet" : "Decision"}</h2>
                  {blocked ? <p>Fix the cause, then choose Check again. You can also reject the order.</p>
                    : <p>Needs {a.required_roles.map(words).join(" or ")}. Expires {time(rec.expires_at)}.</p>}
                  {ownException && <Notice tone="warn">You entered this order, so someone else must approve its exceptions.</Notice>}
                  {!blocked && can("approvals:decide") && !mayApprove && <p className="quiet">Your role cannot approve this one. You can reject it.</p>}
                  {can("approvals:decide") && (
                    <form onSubmit={(e) => { e.preventDefault(); void act(`/recommendations/${rec.id}/decision`, { decision: "approve", reason, quantities }); }}>
                      <Field label={exceptions.length && mayApprove ? "Reason for approving the exceptions" : "Reason"} hint={exceptions.length ? "Required. Kept in the audit trail." : "Required to reject. Kept in the audit trail."}>
                        {(p) => <textarea {...p} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />}
                      </Field>
                      <div className="row">
                        {mayApprove && !ownException && <button className="primary" disabled={busy || (exceptions.length > 0 && !reason.trim())}>Approve and reserve</button>}
                        <button type="button" className="danger" disabled={busy || !reason.trim()} onClick={() => act(`/recommendations/${rec.id}/decision`, { decision: "reject", reason })}>Reject</button>
                      </div>
                    </form>
                  )}
                </>
              ) : (
                <>
                  <h2>Decision</h2>
                  {rec.decision ? <><p>{rec.decision === "edited" ? "Approved with smaller quantities" : words(rec.decision)} by {rec.decided_by}, {time(rec.decided_at)}.</p>{rec.decision_reason && <p>“{rec.decision_reason}”</p>}</>
                    : <p>No decision was made.</p>}
                </>
              )}
            </section>
            <section className="panel">
              <h2>Licence and credit</h2>
              <dl className="facts">
                <dt>Drug licence</dt><dd>{words(a.licence.status)}</dd>
                <dt>Licence expires</dt><dd>{date(a.licence.expiry)}</dd>
                <dt>Order value with GST</dt><dd>{money(a.order_value)}</dd>
                {a.credit && <>
                  <dt>Invoices outstanding</dt><dd>{money(a.credit.outstanding)}</dd>
                  <dt>Of which overdue</dt><dd>{money(a.credit.overdue)}</dd>
                  <dt>Other open orders</dt><dd>{money(a.credit.committed_orders)}</dd>
                  <dt className="total">Exposure after this</dt><dd className="total">{money(a.credit.exposure_after)}</dd>
                  <dt>Credit limit</dt><dd>{money(a.credit.credit_limit)}</dd>
                </>}
              </dl>
            </section>
          </div>
        </div>
      )}
      <section className="panel">
        <h2>History</h2>
        <ol className="timeline">
          {order.timeline.map((e: any) => (
            <li key={e.id}><span className="quiet">{time(e.created_at)}</span><span>{actionLabel(e.action)}, by {e.actor_label}{e.after?.reason && `: “${e.after.reason}”`}</span></li>
          ))}
        </ol>
      </section>
    </>
  );
}
