from datetime import datetime, timezone
import json
import logging
import re
import uuid

from flask import g, has_request_context, request
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

_TRACE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

_PROVIDER = trace.get_tracer_provider()
if not isinstance(_PROVIDER, TracerProvider):
    _PROVIDER = TracerProvider()
    trace.set_tracer_provider(_PROVIDER)

tracer = trace.get_tracer("kfarmer.backend")


def current_trace_id():
    """Return the active request correlation trace_id or OpenTelemetry span trace_id."""
    if has_request_context():
        tid = getattr(g, "trace_id", None)
        if tid:
            return tid
    span_ctx = trace.get_current_span().get_span_context()
    if span_ctx and span_ctx.is_valid:
        return format(span_ctx.trace_id, "032x")
    return None


class JsonLogFormatter(logging.Formatter):
    """Emit structured single-line JSON logs with OpenTelemetry trace correlation."""

    def format(self, record):
        span_ctx = trace.get_current_span().get_span_context()
        span_id = format(span_ctx.span_id, "016x") if (span_ctx and span_ctx.is_valid) else None
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "trace_id": getattr(record, "trace_id", None) or current_trace_id(),
            "span_id": span_id,
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def get_logger(name="kfarmer_backend"):
    """Configure and return the JSON structured logger."""
    log = logging.getLogger(name)
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


logger = get_logger()


def init_observability(app):
    """Attach per-request OpenTelemetry spans and correlation trace_id headers."""

    @app.before_request
    def _start_trace_span():
        span = tracer.start_span(f"{request.method} {request.path}")
        g._otel_span = span
        g._otel_ctx_token = trace.context_api.attach(trace.set_span_in_context(span))
        incoming_tid = (request.headers.get("X-Trace-Id") or "").strip()
        if incoming_tid and _TRACE_ID_RE.fullmatch(incoming_tid):
            g.trace_id = incoming_tid
        else:
            sctx = span.get_span_context()
            g.trace_id = format(sctx.trace_id, "032x") if (sctx and sctx.is_valid) else uuid.uuid4().hex
        span.set_attribute("http.method", request.method)
        span.set_attribute("http.target", request.path)
        span.set_attribute("kfarmer.trace_id", g.trace_id)

    @app.after_request
    def _finish_trace_span(response):
        tid = getattr(g, "trace_id", None)
        if tid:
            response.headers["X-Trace-Id"] = tid
        span = getattr(g, "_otel_span", None)
        if span is not None:
            span.set_attribute("http.status_code", response.status_code)
            span.end()
            g._otel_span = None
        tok = getattr(g, "_otel_ctx_token", None)
        if tok is not None:
            try:
                trace.context_api.detach(tok)
            except Exception:
                pass
            g._otel_ctx_token = None
        return response

    @app.teardown_request
    def _cleanup_trace_span(exc):
        span = getattr(g, "_otel_span", None)
        if exc is not None and span is not None:
            span.record_exception(exc)
        tok = getattr(g, "_otel_ctx_token", None)
        if tok is not None:
            try:
                trace.context_api.detach(tok)
            except Exception:
                pass
            g._otel_ctx_token = None
