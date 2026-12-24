"""Supervisor -> Order, Inventory and Finance in parallel -> approval packet.

Every agent is handed a client bound to its own token, so the graph cannot give
one agent another's data even by mistake.
"""
import logging
import operator
from typing import Annotated, TypedDict

import httpx
from langgraph.graph import END, START, StateGraph

from app import packet as pk

from .llm import Wording, Writer

log = logging.getLogger("pharmaflow.worker")


class ToolError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Tools:
    """One agent's access to the API."""

    def __init__(self, http: httpx.Client, token: str):
        self._http, self._headers = http, {"Authorization": f"Bearer {token}"}

    def _send(self, method: str, path: str, body: dict | None = None) -> dict:
        reply = self._http.request(method, f"/internal/agent{path}", json=body, headers=self._headers)
        if reply.status_code >= 400:
            try:
                code = reply.json()["error"]["code"]
            except (ValueError, KeyError, TypeError):
                code = "api_error"
            raise ToolError(code)
        return reply.json()

    def read(self, name: str) -> dict:
        return self._send("GET", f"/tools/{name}")

    def submit(self, packet: pk.Packet) -> dict:
        return self._send("POST", "/recommendation", packet.model_dump(mode="json"))

    def report_failure(self, code: str) -> dict:
        return self._send("POST", "/failure", {"error": code})


class State(TypedDict, total=False):
    job: dict
    views: Annotated[dict[str, dict], operator.or_]
    findings: Annotated[list[pk.Finding], operator.add]
    packet: pk.Packet
    result: dict


ANALYSTS = {"order": pk.order_finding, "inventory": pk.inventory_finding, "finance": pk.finance_finding}


def _word(action: str, order_no: str, lines: list[dict], flags: list[dict], writer: Writer | None) -> tuple[Wording, str]:
    """Model wording when it is available and true to the records, standard wording otherwise."""
    model, tokens_in, tokens_out = "", 0, 0
    if writer:
        facts = pk.model_facts(order_no, action, lines, flags)
        try:
            draft = writer(facts)
            model, tokens_in, tokens_out = draft.model, draft.tokens_in, draft.tokens_out
            problems = pk.ungrounded(draft.summary, facts)
            if draft.summary.strip() and len(draft.summary) <= 1200 and not problems:
                return draft, "model"
            log.warning("model wording rejected: %d unsupported value(s)", len(problems))
        except Exception as exc:  # an outage, timeout or bad reply must not hold up the order
            log.warning("model unavailable: %s", type(exc).__name__)
    return Wording(pk.template_summary(action, lines, flags), model, tokens_in, tokens_out), "template"


def build(http: httpx.Client, writer: Writer | None):
    def tools(state: State, agent: str) -> Tools:
        return Tools(http, state["job"]["tokens"][agent])

    def analyst(agent: str):
        def node(state: State) -> State:
            view = tools(state, agent).read(agent)
            return {"views": {agent: view}, "findings": [ANALYSTS[agent](view)]}
        return node

    def supervisor(state: State) -> State:
        views, job = state["views"], state["job"]
        lines = views["inventory"]["lines"]
        flags = {agent: views[agent]["flags"] for agent in ANALYSTS}
        ordered = flags["order"] + flags["inventory"] + flags["finance"]
        action = pk.decide_action(lines, ordered)
        wording, source = _word(action, views["order"]["order_no"], lines, ordered, writer)
        return {"packet": pk.Packet(
            tenant_id=job["tenant_id"], order_id=job["order_id"], action=action,
            lines=[{"line_id": l["line_id"], "allocations": [{"batch_id": p["batch_id"], "qty": p["qty"]}
                                                              for p in l["allocations"]]} for l in lines],
            flags=[f["code"] for f in ordered], findings=state["findings"], summary=wording.summary,
            summary_source=source, model_version=wording.model, tokens_in=wording.tokens_in, tokens_out=wording.tokens_out)}

    def submit(state: State) -> State:
        return {"result": tools(state, "supervisor").submit(state["packet"])}

    graph = StateGraph(State)
    graph.add_node("supervisor", supervisor)
    graph.add_node("submit", submit)
    for agent in ANALYSTS:
        graph.add_node(agent, analyst(agent))
        graph.add_edge(START, agent)
    graph.add_edge(list(ANALYSTS), "supervisor")
    graph.add_edge("supervisor", "submit")
    graph.add_edge("submit", END)
    return graph.compile()
