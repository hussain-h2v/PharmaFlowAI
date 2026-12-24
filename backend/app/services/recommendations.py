"""Agent runs and the recommendations they produce."""
from uuid import UUID, uuid4

from .. import packet as pk
from ..config import settings
from ..context import Actor
from ..db import bind_tenant, one
from ..errors import AppError
from ..jsonutil import jsonb, plain
from . import audit, orders, rules


def withdraw(conn, order_id: UUID) -> None:
    """Close whatever review is in flight. Jobs lock before runs, as in claim()."""
    conn.execute("DELETE FROM agent_job WHERE run_id IN (SELECT id FROM agent_run WHERE order_id=%s)", (order_id,))
    conn.execute("""UPDATE agent_run SET status='cancelled', finished_at=now()
                    WHERE order_id=%s AND status IN ('queued','running')""", (order_id,))
    conn.execute("UPDATE recommendation SET status='superseded' WHERE order_id=%s AND status='open'", (order_id,))


def enqueue(conn, actor: Actor, order: dict) -> UUID:
    withdraw(conn, order["id"])
    if order["state"] != "pending_review":
        orders.set_state(conn, actor, order, "pending_review", "order.review_requested")
    run_id = uuid4()
    conn.execute("INSERT INTO agent_run (id, tenant_id, order_id, correlation_id) VALUES (%s,%s,%s,%s)",
                 (run_id, actor.tenant_id, order["id"], order["correlation_id"]))
    conn.execute("INSERT INTO agent_job (run_id, tenant_id) VALUES (%s,%s)", (run_id, actor.tenant_id))
    return run_id


def _publish(conn, actor: Actor, order: dict, assessment: dict, *, source: str, findings: list[pk.Finding],
             summary: str, summary_source: str, run_id: UUID | None = None) -> UUID:
    conn.execute("UPDATE recommendation SET status='superseded' WHERE order_id=%s AND status='open'", (order["id"],))
    rec_id = uuid4()
    conn.execute("""INSERT INTO recommendation (id, tenant_id, order_id, run_id, source, action, assessment, findings,
                      summary, summary_source, fingerprint, policy_version, expires_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, now() + make_interval(mins => %s))""",
                 (rec_id, actor.tenant_id, order["id"], run_id, source, assessment["action"], jsonb(assessment),
                  jsonb([f.model_dump() for f in findings]), summary, summary_source, assessment["fingerprint"],
                  assessment["policy_version"], assessment["expiry_minutes"]))
    state = "manual_review" if assessment["action"] == "manual_review" else "awaiting_approval"
    orders.set_state(conn, actor, order, state, "recommendation.created", after={
        "recommendation_id": rec_id, "run_id": run_id, "source": source, "action": assessment["action"],
        "flags": [f["code"] for f in assessment["flags"]], "policy_version": assessment["policy_version"]})
    return rec_id


def from_rules(conn, actor: Actor, order: dict, assessment: dict | None = None) -> UUID:
    """The same recommendation without the agents. Used when they are offline or data has changed."""
    withdraw(conn, order["id"])
    assessment = assessment or rules.assess(conn, order["id"])
    views = pk.tool_views(assessment, bool(order["note"].strip()))
    system = Actor(tenant_id=actor.tenant_id, type="system", label="rules engine", request_id=actor.request_id)
    return _publish(conn, system, order, assessment, source="rules",
                    findings=[pk.order_finding(views["order"]), pk.inventory_finding(views["inventory"]),
                              pk.finance_finding(views["finance"])],
                    summary=pk.template_summary(assessment["action"], assessment["lines"], assessment["flags"]),
                    summary_source="template")


# Worker side -----------------------------------------------------------------

def _finish_failed(conn, tenant_id: UUID, run_id: UUID, error: str) -> None:
    run = one(conn, """UPDATE agent_run SET status='failed', error=%s, finished_at=now()
                       WHERE id=%s RETURNING order_id, correlation_id""", (error, run_id))
    conn.execute("DELETE FROM agent_job WHERE run_id=%s", (run_id,))
    audit.record(conn, Actor(tenant_id=tenant_id, type="system", label="agent queue"), "agent_run.failed", "order",
                 run["order_id"], after={"run_id": run_id, "error": error}, correlation_id=run["correlation_id"])


def claim(conn) -> dict | None:
    """Take the next job. A worker that dies loses its lease and the job is taken again."""
    while job := one(conn, """SELECT run_id, tenant_id, attempts FROM agent_job WHERE lease_until <= now()
                              ORDER BY lease_until LIMIT 1 FOR UPDATE SKIP LOCKED"""):
        bind_tenant(conn, job["tenant_id"])
        if job["attempts"] >= settings().agent_max_attempts:
            _finish_failed(conn, job["tenant_id"], job["run_id"], "worker_lost")
            continue
        conn.execute("""UPDATE agent_job SET attempts=attempts+1, lease_until=now() + make_interval(secs => %s)
                        WHERE run_id=%s""", (settings().agent_lease_seconds, job["run_id"]))
        run = one(conn, "UPDATE agent_run SET status='running', attempts=%s WHERE id=%s RETURNING id, tenant_id, order_id",
                  (job["attempts"] + 1, job["run_id"]))
        return run
    return None


def _live_run(conn, run_id: UUID) -> dict:
    one(conn, "SELECT run_id FROM agent_job WHERE run_id=%s FOR UPDATE", (run_id,))
    run = one(conn, "SELECT * FROM agent_run WHERE id=%s FOR UPDATE", (run_id,))
    if not run or run["status"] != "running":
        raise AppError(409, "run_closed", "This run is no longer active.")
    return run


def tool(conn, order_id: UUID, run_id: UUID, name: str) -> dict:
    run = one(conn, "SELECT status FROM agent_run WHERE id=%s", (run_id,))
    if not run or run["status"] != "running":
        raise AppError(409, "run_closed", "This run is no longer active.")
    note = one(conn, "SELECT note FROM sales_order WHERE id=%s", (order_id,))["note"]
    return pk.tool_views(rules.assess(conn, order_id), bool(note.strip()))[name]


def submit(conn, actor: Actor, order_id: UUID, run_id: UUID, packet: pk.Packet) -> dict:
    """Accept a packet only if it matches what the rules engine says right now.

    An agent cannot change a quantity, drop a flag, cite a record that is not
    part of the case, or put an unsupported number in front of an approver.
    """
    order = orders.lock_order(conn, order_id)
    run = _live_run(conn, run_id)
    if packet.order_id != order_id or packet.tenant_id != actor.tenant_id:
        raise AppError(422, "packet_rejected", "The packet names a different order or tenant.")
    assessment = rules.assess(conn, order_id)
    expected = {str(l["line_id"]): [(str(p["batch_id"]), p["qty"]) for p in l["allocations"]] for l in assessment["lines"]}
    offered = {str(l.line_id): [(str(p.batch_id), p.qty) for p in l.allocations] for l in packet.lines}
    if (packet.action != assessment["action"] or offered != expected
            or sorted(packet.flags) != sorted(f["code"] for f in assessment["flags"])):
        raise AppError(422, "packet_mismatch", "The packet does not match the current stock, credit and licence checks.")
    views = pk.tool_views(assessment, bool(order["note"].strip()))
    trusted = {"order": pk.order_finding(views["order"]), "inventory": pk.inventory_finding(views["inventory"]),
               "finance": pk.finance_finding(views["finance"])}
    if {f.agent: f for f in packet.findings} != trusted:
        raise AppError(422, "packet_mismatch", "The findings do not match the records they cite.")
    facts = plain(pk.model_facts(assessment["order_no"], assessment["action"], assessment["lines"], assessment["flags"]))
    if packet.summary_source == "model" and pk.ungrounded(packet.summary, facts):
        raise AppError(422, "ungrounded_summary", "The summary contains values that are not in the records.")
    if packet.summary_source == "template" and packet.summary != pk.template_summary(
            assessment["action"], assessment["lines"], assessment["flags"]):
        raise AppError(422, "packet_mismatch", "The summary is not the standard wording it claims to be.")
    rec_id = _publish(conn, actor, order, assessment, source="agent", findings=packet.findings, run_id=run_id,
                      summary=packet.summary, summary_source=packet.summary_source)
    conn.execute("DELETE FROM agent_job WHERE run_id=%s", (run["id"],))
    conn.execute("""UPDATE agent_run SET status='succeeded', model_version=%s, tokens_in=%s, tokens_out=%s, error='',
                      finished_at=now() WHERE id=%s""",
                 (packet.model_version, packet.tokens_in, packet.tokens_out, run_id))
    return {"recommendation_id": rec_id}


def fail(conn, actor: Actor, run_id: UUID, error: str) -> dict:
    run = _live_run(conn, run_id)
    if run["attempts"] >= settings().agent_max_attempts:
        _finish_failed(conn, actor.tenant_id, run_id, error)
        return {"retry": False}
    conn.execute("UPDATE agent_run SET status='queued', error=%s WHERE id=%s", (error, run_id))
    conn.execute("UPDATE agent_job SET lease_until=now() + make_interval(secs => %s) WHERE run_id=%s",
                 (2 ** run["attempts"], run_id))
    return {"retry": True}
