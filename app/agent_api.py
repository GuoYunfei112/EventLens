"""Local endpoints for autonomous research in the original studio."""

import json
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Thread

from flask import jsonify, request, send_from_directory

from agents import engines, daily_rank, range_stats
from agents.coordinator import respond
from agents.reporting import workflow_entry
from studio_api import calendar

ROOT = Path(__file__).resolve().parent
HEARTBEAT_SECONDS = 3
FAILURE = {"status": "error", "headline": "本次研究未能完成，请检查数据和参数。"}
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")


def _response(body, **kwargs):
    from agents.workbench import targets

    question = body.get("question") if isinstance(body, dict) else None
    if (
        isinstance(body, dict)
        and not body.get("manual")
        and not body.get("csv")
        and range_stats.matches(question)
    ):
        report = range_stats.respond(
            body, emit=kwargs.get("emit"), cancel=kwargs.get("cancel")
        )
    elif (
        isinstance(body, dict)
        and body.get("engine", "rules") == "rules"
        and not body.get("manual")
        and not body.get("csv")
        and daily_rank.matches(question)
    ):
        report = daily_rank.respond(
            body, emit=kwargs.get("emit"), cancel=kwargs.get("cancel")
        )
    else:
        report = respond(body, **kwargs)
    if not body.get("csv") and (link := targets(report)):
        report["workbench"] = link
    return report


def _stream(body, logger):
    """One worker per live request. No Flask request context crosses threads."""
    events = Queue(maxsize=32)
    stopped = Event()

    def put(data, final=False):
        line = _json(data) + b"\n"
        while not stopped.is_set():
            try:
                events.put((line, final), timeout=0.1)
                return
            except Full:
                continue

    def public_text(value, size):
        if not isinstance(value, str):
            return ""
        for key in ("key", "csv"):
            private = body.get(key)
            if isinstance(private, str) and private and private in value:
                return "敏感内容已隐藏。"
        return value[:size]

    def emit(step):
        if stopped.is_set():
            raise InterruptedError
        if not isinstance(step, dict) or step.get("state") not in ("pending", "done", "skipped"):
            return
        event = dict(
            type="progress",
            title=public_text(step.get("title"), 160),
            detail=public_text(step.get("detail"), 1200),
            state=step["state"],
        )
        if "workflow" in step:
            private = tuple(body[k] for k in ("key", "csv", "base_url") if isinstance(body.get(k), str))
            row = workflow_entry(step["workflow"], private)
            if row:
                event.update(workflow=row, title=row["title"], detail=row["detail"] or row["purpose"])
        put(event)

    def work():
        try:
            report = _response(body, emit=emit, cancel=stopped.is_set)
            if not stopped.is_set():
                put(dict(type="result", report=report), final=True)
        except Exception as exc:
            if not stopped.is_set():
                # Do not log request bodies, tool responses, credentials or exception text.
                logger.error("Agent stream failed (%s)", type(exc).__name__)
                put(dict(type="result", report=FAILURE), final=True)

    try:
        Thread(target=work, name="EventLens-research", daemon=True).start()
        while True:
            try:
                line, final = events.get(timeout=HEARTBEAT_SECONDS)
            except Empty:
                # Trigger a write during long model calls so the server can detect disconnects.
                yield b'{"type":"heartbeat"}\n'
                continue
            yield line
            if final:
                return
    finally:
        stopped.set()


def register(server, local_sender):
    from agents import profiles

    profiles.register(server, local_sender)

    @server.get("/examples/<name>")
    def example(name):
        if name not in {"did.csv", "rd.csv", "iv.csv"}:
            return "", 404
        return send_from_directory(ROOT / "examples", name, max_age=0)

    @server.get("/api/agent/info")
    def agent_info():
        from agents.web_research import channels

        return (
            jsonify(**engines.info(), as_of=calendar()[-1], stream=True, search_channels=channels()),
            200,
            HEADERS,
        )

    @server.post("/api/agent", defaults={"stream": False})
    @server.post("/api/agent/stream", defaults={"stream": True})
    def agent(stream):
        if not local_sender():
            return jsonify(error="请从本机打开研究页面。"), 403
        if not request.content_length or request.content_length > 7 * 1024**2:
            return jsonify(error="请求过大或为空，请检查输入。"), 413
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="请发送 JSON 对象。"), 400
        try:
            from agents.limits import validate

            validate(body.get("limits", {}))
            body = profiles.resolve(body)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400, HEADERS
        if stream:
            return server.response_class(
                _stream(body, server.logger),
                mimetype="application/x-ndjson",
                headers={**HEADERS, "X-Accel-Buffering": "no"},
            )
        try:
            payload = _json(_response(body))
            status = 200
        except Exception as exc:
            # Never log request bodies, provider responses, uploaded cells, or credentials.
            server.logger.error("Agent execution failed (%s)", type(exc).__name__)
            payload = _json(FAILURE)
            status = 500
        return server.response_class(payload, status=status, mimetype="application/json", headers=HEADERS)
