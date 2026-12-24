"""The only door the agent worker has. It holds no database credentials.

A worker secret lets it claim a job. Each agent then gets its own short-lived
token, good for one tool on one order of one tenant.
"""
import secrets
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, StringConstraints

from ..auth import agent_claims, issue_agent_token, request_id
from ..config import settings
from ..context import Actor
from ..db import system_tx, tenant_tx
from ..errors import AppError
from ..jsonutil import ok
from ..packet import Packet
from ..services import recommendations

router = APIRouter(prefix="/internal/agent")


@router.post("/claim")
def claim(x_worker_secret: str = Header("")):
    if not secrets.compare_digest(x_worker_secret.encode(), settings().worker_secret.encode()):
        raise AppError(401, "bad_worker_secret", "Unknown worker.")
    with system_tx() as conn:
        run = recommendations.claim(conn)
    if not run:
        return ok({"job": None})
    tokens = {agent: issue_agent_token(run["tenant_id"], run["id"], run["order_id"], agent)
              for agent in ("supervisor", "order", "inventory", "finance")}
    return ok({"job": {"run_id": run["id"], "tenant_id": run["tenant_id"], "order_id": run["order_id"], "tokens": tokens}})


def _log(claims: dict, tool: str, outcome: str, started: float) -> None:
    # Its own transaction: a refused or failed call is still on the trace.
    with tenant_tx(UUID(claims["tid"])) as conn:
        conn.execute("""INSERT INTO agent_tool_call (tenant_id, run_id, agent, tool, outcome, latency_ms)
                        VALUES (%s,%s,%s,%s,%s,%s)""",
                     (claims["tid"], claims["run"], claims["agent"], tool, outcome, round((time.monotonic() - started) * 1000)))


def _call(claims: dict, tool: str, allowed_agent: str, action):
    started, outcome = time.monotonic(), "error"
    try:
        if claims["agent"] != allowed_agent:
            raise AppError(403, "tool_not_allowed", f"The {claims['agent']} agent may not use this tool.")
        with tenant_tx(UUID(claims["tid"])) as conn:
            result = action(conn)
        outcome = "ok"
        return ok(result)
    except AppError as exc:
        outcome = exc.code
        raise
    finally:
        _log(claims, tool, outcome, started)


@router.get("/tools/{name}")
def read_tool(name: Literal["order", "inventory", "finance"], claims: dict = Depends(agent_claims)):
    return _call(claims, f"read_{name}", name,
                 lambda conn: recommendations.tool(conn, UUID(claims["order"]), UUID(claims["run"]), name))


@router.post("/recommendation")
def submit(packet: Packet, request: Request, claims: dict = Depends(agent_claims)):
    actor = Actor(tenant_id=UUID(claims["tid"]), type="agent", label="supervisor agent", request_id=request_id(request))
    return _call(claims, "submit_recommendation", "supervisor", lambda conn: recommendations.submit(
        conn, actor, UUID(claims["order"]), UUID(claims["run"]), packet))


class FailureIn(BaseModel):
    error: Annotated[str, StringConstraints(pattern=r"^[a-z_]{1,60}$")]


@router.post("/failure")
def failure(body: FailureIn, request: Request, claims: dict = Depends(agent_claims)):
    actor = Actor(tenant_id=UUID(claims["tid"]), type="agent", label="supervisor agent", request_id=request_id(request))
    return _call(claims, "report_failure", "supervisor",
                 lambda conn: recommendations.fail(conn, actor, UUID(claims["run"]), body.error))
