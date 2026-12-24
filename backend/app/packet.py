"""The contract between the agents and the API, shared by both processes.

Pure functions and schemas only: no database, no network. The rules-only path
uses the same functions, so an order reads the same when the agents are offline.
"""
import re
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

AgentName = Literal["order", "inventory", "finance"]
Action = Literal["reserve_full", "reserve_partial", "manual_review"]

ORDER_FLAGS = {"customer_on_hold", "licence_missing", "licence_expired", "licence_expiring",
               "product_inactive", "controlled_product"}
FINANCE_FLAGS = {"overdue_balance", "credit_limit_exceeded"}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Evidence(Strict):
    type: Literal["product", "batch", "party", "invoice"]
    id: UUID
    label: str = Field(max_length=40)


class Finding(Strict):
    agent: AgentName
    headline: str = Field(max_length=300)
    flags: list[str]
    evidence: list[Evidence]
    confidence: Literal["high", "medium", "low"]
    uncertainties: list[str]


class Pick(Strict):
    batch_id: UUID
    qty: int = Field(gt=0)


class ProposedLine(Strict):
    line_id: UUID
    allocations: list[Pick]


class Packet(Strict):
    tenant_id: UUID
    order_id: UUID
    action: Action
    lines: list[ProposedLine]
    flags: list[str]
    findings: list[Finding] = Field(min_length=3, max_length=3)
    summary: str = Field(min_length=1, max_length=1200)
    summary_source: Literal["model", "template"]
    model_version: str = Field("", max_length=100)
    tokens_in: int = Field(0, ge=0)
    tokens_out: int = Field(0, ge=0)


def tool_views(assessment: dict, has_note: bool) -> dict[AgentName, dict]:
    """Split one assessment into what each agent is allowed to see."""
    a = assessment
    head = {"order_id": a["order_id"], "order_no": a["order_no"], "customer": a["customer"]["code"]}

    def flags(keep):
        return [f for f in a["flags"] if keep(f["code"])]

    return {
        "order": {**head, "customer_id": a["customer"]["id"], "licence": a["licence"], "has_note": has_note,
                  "lines": [{k: line[k] for k in ("line_id", "product_id", "sku", "requested")} for line in a["lines"]],
                  "flags": flags(lambda c: c in ORDER_FLAGS)},
        "inventory": {**head, "lines": [{k: line[k] for k in (
                          "line_id", "product_id", "sku", "requested", "available", "proposed", "short",
                          "allocations", "excluded_batches")} for line in a["lines"]],
                      "flags": flags(lambda c: c not in ORDER_FLAGS | FINANCE_FLAGS)},
        "finance": {**head, "customer_id": a["customer"]["id"], "credit": a["credit"],
                    "flags": flags(lambda c: c in FINANCE_FLAGS)},
    }


def _evidence(refs: list[dict]) -> list[dict]:
    return list({(r["type"], str(r["id"])): r for r in refs}.values())


def _finding(agent: AgentName, view: dict, clear: str, refs: list[dict], uncertainties: list[str]) -> Finding:
    flags = view["flags"]
    return Finding(agent=agent, headline=" ".join(f["message"] for f in flags)[:300] or clear,
                   flags=[f["code"] for f in flags],
                   evidence=_evidence(refs + [e for f in flags for e in f["evidence"]]),
                   confidence="medium" if uncertainties else "high", uncertainties=uncertainties)


def order_finding(view: dict) -> Finding:
    unsure = ["The order has a note that was not analysed. Read it before deciding."] if view["has_note"] else []
    if view["licence"]["status"] == "missing":
        unsure.append("The customer's licence details are incomplete.")
    return _finding("order", view, f"{view['customer']}'s licence is valid and every line is a known product.",
                    [{"type": "party", "id": view["customer_id"], "label": view["customer"]},
                     *({"type": "product", "id": l["product_id"], "label": l["sku"]} for l in view["lines"])], unsure)


def inventory_finding(view: dict) -> Finding:
    picks = [p for line in view["lines"] for p in line["allocations"]]
    unsure = [f"{line['sku']} has {sum(b['available'] for b in line['excluded_batches'])} units in batches that "
              "cannot be used. Check whether their records are right."
              for line in view["lines"] if line["short"] and line["excluded_batches"]]
    return _finding("inventory", view, "Every line can be filled in full, earliest expiry first.",
                    [{"type": "batch", "id": p["batch_id"], "label": p["batch_no"]} for p in picks], unsure)


def finance_finding(view: dict) -> Finding:
    credit, unsure = view["credit"], []
    if Decimal(str(credit["credit_limit"])) == 0:
        unsure.append("No credit limit is set for this customer.")
    if Decimal(str(credit["outstanding"])) == 0:
        unsure.append("No open invoices are recorded. If some are missing, exposure is understated.")
    return _finding("finance", view, "Nothing is overdue and the order is within the credit limit.",
                    [{"type": "party", "id": view["customer_id"], "label": view["customer"]}], unsure)


def decide_action(lines: list[dict], flags: list[dict]) -> Action:
    if any(f["severity"] == "block" for f in flags):
        return "manual_review"
    return "reserve_partial" if any(line["short"] for line in lines) else "reserve_full"


def template_summary(action: Action, lines: list[dict], flags: list[dict]) -> str:
    requested = sum(line["requested"] for line in lines)
    proposed = sum(line["proposed"] for line in lines)
    lead = {
        "reserve_full": f"Reserve all {requested} units.",
        "reserve_partial": f"Reserve {proposed} of {requested} units and leave {requested - proposed} unfilled.",
        "manual_review": "This order cannot be approved as it stands.",
    }[action]
    reasons = [f["message"] for f in flags if f["severity"] != "notice"]
    text = " ".join([lead, *reasons]) if reasons else f"{lead} No exceptions were found."
    return text if len(text) <= 1200 else text[:1197] + "..."


# What the model may see, and what it may say --------------------------------

def model_facts(order_no: str, action: Action, lines: list[dict], flags: list[dict]) -> dict:
    """Codes and numbers only. Names, notes and other free text never reach the model,
    so instructions hidden in an order note or an imported name have no way in."""
    return {"order_no": order_no, "action": action,
            "lines": [{k: line[k] for k in ("sku", "requested", "available", "proposed", "short")} for line in lines],
            "flags": [{"code": f["code"], "severity": f["severity"], "facts": f["facts"]} for f in flags]}


_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CODE_KEYS = {"order_no", "sku", "customer", "batch_no"}
_FORBIDDEN = re.compile(r"\b(approved|released|dispatched|shipped|substitut\w*|alternative\w*|dos(e|age)\w*|patient\w*)\b", re.I)


def _collect(value, key, numbers: set, codes: set) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _collect(v, k, numbers, codes)
    elif isinstance(value, list):
        for v in value:
            _collect(v, key, numbers, codes)
    elif key in _CODE_KEYS:
        codes.add(str(value))
    elif key == "expiry":
        day = date.fromisoformat(str(value)[:10])
        codes.update({day.isoformat(), f"{day:%d %b %Y}", f"{day.day} {day:%b %Y}", f"{day.day} {day:%B %Y}"})
    elif not isinstance(value, bool) and _NUMBER.fullmatch(str(value)):
        numbers.add(Decimal(str(value)))


def ungrounded(text: str, facts: dict) -> list[str]:
    """Everything in `text` that the facts do not support. Empty means it can be shown."""
    numbers: set[Decimal] = set()
    codes: set[str] = set()
    _collect(facts, "", numbers, codes)
    problems = [m.group(0) for m in _FORBIDDEN.finditer(text)]
    for code in sorted(codes, key=len, reverse=True):
        text = text.replace(code, " ")
    problems += [n for n in _NUMBER.findall(text) if Decimal(n.replace(",", "")) not in numbers]
    return problems
