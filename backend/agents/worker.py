"""The agent process: claim a job, run the graph, repeat.  python -m agents.worker"""
import logging
import re
import signal
import threading

import httpx

from .config import WorkerSettings
from .graph import Tools, ToolError, build
from .llm import Writer, build_writer

log = logging.getLogger("pharmaflow.worker")


def run_one(http: httpx.Client, worker_secret: str, writer: Writer | None) -> bool:
    """Handle one job. Returns False when the queue is empty."""
    reply = http.post("/internal/agent/claim", headers={"X-Worker-Secret": worker_secret})
    reply.raise_for_status()
    job = reply.json()["job"]
    if not job:
        return False
    try:
        build(http, writer).invoke({"job": job, "views": {}, "findings": []})
        log.info("run %s submitted", job["run_id"])
    except Exception as exc:
        code = exc.code if isinstance(exc, ToolError) else "agent_error"
        log.warning("run %s failed: %s (%s)", job["run_id"], code, type(exc).__name__)
        try:
            Tools(http, job["tokens"]["supervisor"]).report_failure(code if re.fullmatch(r"[a-z_]{1,60}", code) else "agent_error")
        except (ToolError, httpx.HTTPError):
            pass  # the lease runs out and the job is retried
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings, stop = WorkerSettings(), threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    writer = build_writer(settings)
    log.info("worker ready, model: %s", settings.llm_provider)
    with httpx.Client(base_url=settings.api_url, timeout=20) as http:
        while not stop.is_set():
            try:
                busy = run_one(http, settings.worker_secret, writer)
            except httpx.HTTPError as exc:
                log.warning("API unreachable: %s", type(exc).__name__)
                busy = False
            if not busy:
                stop.wait(settings.poll_seconds)


if __name__ == "__main__":
    main()
