"""A tiny tracer for agents, shaped like OpenTelemetry.

Spans nest (agent run -> model call / tool call), carry GenAI semantic-convention attributes
(gen_ai.request.model, gen_ai.usage.input_tokens, gen_ai.tool.name, ...), and export as OTLP JSON,
so the same file can be sent to Jaeger, Tempo, Honeycomb or any OTLP collector.

    tracer = Tracer(service="support-agent")
    with tracer.span("invoke_agent", "agent", **{"gen_ai.agent.name": "support"}):
        with tracer.span("chat claude-opus-5-5", "llm") as s:
            ...
            s.attrs["gen_ai.usage.input_tokens"] = 1234
"""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional


class VirtualClock:
    """Simulated time in seconds: the demo 'waits' by advancing it, so runs are instant and repeatable."""

    def __init__(self, start: float = 1_766_000_000.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, ms: float) -> None:
        self.t += ms / 1000


@dataclass
class Span:
    name: str
    kind: str                         # agent | llm | tool
    trace_id: str
    span_id: str
    parent_id: str = ""
    start: float = 0.0                # seconds since epoch
    end: float = 0.0
    attrs: Dict[str, Any] = field(default_factory=dict)
    status: str = "ok"                # ok | error
    error: str = ""

    @property
    def ms(self) -> float:
        return (self.end - self.start) * 1000


class Tracer:
    def __init__(self, service: str = "agent", clock: Callable[[], float] = time.time, seed: Optional[int] = None):
        self.service, self.clock = service, clock
        self.spans: List[Span] = []
        self._stack: List[Span] = []
        self._n = 0
        self._seed = seed
        self.trace_id = self._id(32)

    def _id(self, width: int) -> str:
        self._n += 1
        if self._seed is not None:                       # repeatable ids for tests and demos
            return f"{self._seed:08x}{self._n:024x}"[-width:]
        return os.urandom(width // 2).hex()

    @contextmanager
    def span(self, name: str, kind: str, **attrs) -> Iterator[Span]:
        s = Span(name, kind, self.trace_id, self._id(16), self._stack[-1].span_id if self._stack else "",
                 self.clock(), attrs=dict(attrs))
        self._stack.append(s)
        try:
            yield s
        except Exception as exc:
            s.status, s.error = "error", f"{type(exc).__name__}: {exc}"
            raise
        finally:
            s.end = self.clock()
            self._stack.pop()
            self.spans.append(s)

    def record(self, name: str, kind: str, start: float, end: float, status: str = "ok", error: str = "",
               **attrs) -> Span:
        """Add a finished span with explicit times (for work that ran concurrently)."""
        s = Span(name, kind, self.trace_id, self._id(16), self._stack[-1].span_id if self._stack else "",
                 start, end, dict(attrs), status, error)
        self.spans.append(s)
        return s

    # ---- OTLP JSON ----
    def to_otlp(self) -> Dict[str, Any]:
        def val(v):
            if isinstance(v, bool):
                return {"boolValue": v}
            if isinstance(v, int):
                return {"intValue": str(v)}
            if isinstance(v, float):
                return {"doubleValue": v}
            return {"stringValue": v if isinstance(v, str) else json.dumps(v)}

        spans = []
        for s in sorted(self.spans, key=lambda s: (s.start, s.end)):
            attrs = dict(s.attrs, **{"agent_trace.kind": s.kind})
            spans.append({
                "traceId": s.trace_id, "spanId": s.span_id, "parentSpanId": s.parent_id, "name": s.name,
                "kind": 3 if s.kind == "llm" else 1,            # CLIENT for model calls, INTERNAL otherwise
                "startTimeUnixNano": str(int(round(s.start * 1e9))), "endTimeUnixNano": str(int(round(s.end * 1e9))),
                "attributes": [{"key": k, "value": val(v)} for k, v in attrs.items()],
                "status": {"code": 2, "message": s.error} if s.status == "error" else {"code": 1},
            })
        return {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": self.service}}]},
            "scopeSpans": [{"scope": {"name": "agent-trace-viewer", "version": "0.1.0"}, "spans": spans}]}]}

    def save(self, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_otlp(), indent=1))
        return path


def load(path) -> List[Span]:
    """Read OTLP JSON (from this tool or any OTLP exporter) back into spans."""
    data = json.loads(Path(path).read_text())
    out = []
    for rs in data.get("resourceSpans", []):
        for ss in rs.get("scopeSpans", []):
            for sp in ss.get("spans", []):
                attrs = {}
                for a in sp.get("attributes", []):
                    v = a["value"]
                    attrs[a["key"]] = (int(v["intValue"]) if "intValue" in v else v.get("doubleValue",
                                       v.get("boolValue", v.get("stringValue"))))
                kind = attrs.pop("agent_trace.kind", "llm" if "gen_ai.request.model" in attrs
                                 else "tool" if "gen_ai.tool.name" in attrs else "agent")
                st = sp.get("status", {})
                out.append(Span(sp["name"], kind, sp["traceId"], sp["spanId"], sp.get("parentSpanId", ""),
                                int(sp["startTimeUnixNano"]) / 1e9, int(sp["endTimeUnixNano"]) / 1e9, attrs,
                                "error" if st.get("code") == 2 else "ok", st.get("message", "")))
    return sorted(out, key=lambda s: (s.start, -s.end))
