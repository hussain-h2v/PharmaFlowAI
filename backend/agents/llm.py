"""The model's one job: word the summary an approver reads.

It gets codes and numbers, never names or notes, and has no tools. What it
writes is checked against the records before anyone sees it.
"""
import json
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field

from .config import WorkerSettings

PROMPT = """You write short summaries for the person approving a pharmaceutical distributor's order.
You receive JSON facts from the rules engine. In two to four plain sentences, say what is proposed and
what the approver should weigh up, most serious point first.
Use only numbers and codes that appear in the facts, written exactly as they appear. Do not calculate.
Mention every flag whose severity is "exception" or "block".
Do not say the order is approved or released: a person decides that. Do not suggest other medicines,
doses or anything clinical."""


class Draft(BaseModel):
    summary: str = Field(description="Two to four plain sentences.")


@dataclass
class Wording:
    summary: str
    model: str
    tokens_in: int = 0
    tokens_out: int = 0


Writer = Callable[[dict], Wording]


def build_writer(s: WorkerSettings) -> Writer | None:
    if s.llm_provider == "none":
        return None
    missing = [n for n in ("endpoint", "api_key", "deployment", "api_version") if not getattr(s, f"azure_openai_{n}")]
    if missing:
        raise SystemExit("Missing settings: " + ", ".join(f"AZURE_OPENAI_{n.upper()}" for n in missing))
    from langchain_openai import AzureChatOpenAI

    model = AzureChatOpenAI(
        azure_endpoint=s.azure_openai_endpoint, api_key=s.azure_openai_api_key, azure_deployment=s.azure_openai_deployment,
        api_version=s.azure_openai_api_version, timeout=s.llm_timeout_seconds, max_retries=1,
    ).with_structured_output(Draft, include_raw=True)

    def write(facts: dict) -> Wording:
        reply = model.invoke([("system", PROMPT), ("human", json.dumps(facts))])
        if reply["parsing_error"] or not reply["parsed"]:
            raise ValueError("unreadable model reply")
        usage = reply["raw"].usage_metadata or {}
        return Wording(reply["parsed"].summary, f"azure_openai/{s.azure_openai_deployment}",
                       usage.get("input_tokens", 0), usage.get("output_tokens", 0))

    return write
