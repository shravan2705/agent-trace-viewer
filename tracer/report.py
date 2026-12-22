"""Read a trace and say where the time, tokens and money went, and what to fix.

Findings are plain rules over spans, so they work on any trace with GenAI attributes:
  retry-after-error     a tool failed and was called again (how long the failure cost)
  repeated-call         same tool, same arguments, same run (the answer was already in context)
  serial-tools          tool calls from one model turn ran one after another (could run together)
  one-tool-per-turn     every turn called a single tool, so each lookup cost a model call
  large-tool-result     a tool result over N tokens is carried in every later model call
  context-growth        input tokens per model call grow more than 3x over the run
  dominant-span         one span takes over half the run
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List

from .trace import Span

PRICE_PER_MTOK = (5.0, 25.0)     # illustrative USD per million tokens (input, output); set your model's prices
LARGE_RESULT = 1000              # tokens


def summarize(spans: List[Span]) -> Dict[str, Any]:
    root = min(spans, key=lambda s: (s.start, -s.end))
    llm = [s for s in spans if s.kind == "llm"]
    tools = [s for s in spans if s.kind == "tool"]
    tin = sum(s.attrs.get("gen_ai.usage.input_tokens", 0) for s in llm)
    tout = sum(s.attrs.get("gen_ai.usage.output_tokens", 0) for s in llm)
    return {"wall_ms": root.ms, "llm_calls": len(llm), "tool_calls": len(tools),
            "llm_ms": sum(s.ms for s in llm), "tool_ms": sum(s.ms for s in tools),
            "errors": sum(s.status == "error" for s in spans), "input_tokens": tin, "output_tokens": tout,
            "cost": (tin * PRICE_PER_MTOK[0] + tout * PRICE_PER_MTOK[1]) / 1e6}


def findings(spans: List[Span]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    root = min(spans, key=lambda s: (s.start, -s.end))
    tools = sorted([s for s in spans if s.kind == "tool"], key=lambda s: s.start)
    llm = sorted([s for s in spans if s.kind == "llm"], key=lambda s: s.start)

    def key(s):
        return (s.attrs.get("gen_ai.tool.name"), s.attrs.get("gen_ai.tool.call.arguments"))

    seen_ok: Dict[Any, Span] = {}
    failed: Dict[Any, Span] = {}
    for s in tools:
        k = key(s)
        if k in failed and s.status == "ok":
            f = failed.pop(k)
            out.append({"rule": "retry-after-error", "span": s.name, "saving_ms": f.ms,
                        "detail": f"{k[0]} failed after {f.ms:,.0f} ms ({f.error}) and was retried. "
                                  f"A shorter timeout fails faster; the retry is what got the answer."})
        if s.status == "error":
            failed[k] = s
        elif k in seen_ok:
            out.append({"rule": "repeated-call", "span": s.name, "saving_ms": s.ms,
                        "detail": f"{k[0]}({k[1]}) was already answered at turn {seen_ok[k].attrs.get('agent.turn')}; "
                                  f"the repeat at turn {s.attrs.get('agent.turn')} cost {s.ms:,.0f} ms plus a model turn."})
        else:
            seen_ok[k] = s

    by_turn: Dict[Any, List[Span]] = defaultdict(list)
    for s in tools:
        by_turn[s.attrs.get("agent.turn")].append(s)
    for turn, group in by_turn.items():
        if len(group) > 1 and all(b.start >= a.end - 1e-6 for a, b in zip(group, group[1:])):
            total = sum(s.ms for s in group)
            out.append({"rule": "serial-tools", "span": f"turn {turn}", "saving_ms": total - max(s.ms for s in group),
                        "detail": f"{len(group)} independent tool calls ran one after another ({total:,.0f} ms); "
                                  f"run together they'd take {max(s.ms for s in group):,.0f} ms."})

    # Separate turns that could have been one: consecutive model turns that each called a single
    # read-only tool, none of which needed the previous one's answer, are reported by the tool names.
    singles = [g[0] for t, g in sorted(by_turn.items(), key=lambda kv: kv[0] or 0) if len(g) == 1]
    if len(llm) > 3 and len(singles) >= 3 and not any(len(g) > 1 for g in by_turn.values()):
        out.append({"rule": "one-tool-per-turn", "span": "run", "saving_ms": 0,
                    "detail": f"every one of {len(singles)} tool turns called exactly one tool, so each needed its own "
                              f"model call. Ask for independent lookups together (and enable parallel tool use)."})

    for s in tools:
        n = s.attrs.get("agent.result_tokens", 0)
        if n > LARGE_RESULT:
            later = [c for c in llm if c.start >= s.end]
            out.append({"rule": "large-tool-result", "span": s.name, "saving_ms": 0, "tokens": n * len(later),
                        "detail": f"{s.attrs.get('gen_ai.tool.name')} returned ~{n:,} tokens, re-sent in {len(later)} later "
                                  f"model call(s) (~{n * len(later):,} input tokens). Ask for a summary or trim the payload."})

    ins = [c.attrs.get("gen_ai.usage.input_tokens", 0) for c in llm]
    if len(ins) >= 3 and ins[-1] > 3 * ins[0]:
        out.append({"rule": "context-growth", "span": "run", "saving_ms": 0,
                    "detail": "input tokens per model call: " + " → ".join(f"{x:,}" for x in ins) +
                              f" ({ins[-1] / ins[0]:.1f}x). Every turn re-reads the whole history."})

    top = max((s for s in spans if s is not root), key=lambda s: s.ms, default=None)
    if top is not None and top.ms > 0.5 * root.ms:
        out.append({"rule": "dominant-span", "span": top.name, "saving_ms": 0,
                    "detail": f"{top.name} is {top.ms / root.ms:.0%} of the run."})
    return out


def waterfall(spans: List[Span], width: int = 48) -> str:
    root = min(spans, key=lambda s: (s.start, -s.end))
    total = root.end - root.start or 1e-9
    depth = {root.span_id: 0}
    lines = []
    for s in sorted(spans, key=lambda s: (s.start, -s.end, s.kind != "llm")):
        d = depth.get(s.parent_id, -1) + 1 if s is not root else 0
        depth[s.span_id] = d
        a = int((s.start - root.start) / total * width)
        b = max(a + 1, int(round((s.end - root.start) / total * width)))
        bar = " " * a + ("x" if s.status == "error" else {"llm": "█", "tool": "▒", "agent": "─"}[s.kind]) * (b - a)
        extra = ""
        if s.kind == "llm":
            extra = f"{s.attrs.get('gen_ai.usage.input_tokens', 0):>6,} in {s.attrs.get('gen_ai.usage.output_tokens', 0):>4,} out"
        elif s.status == "error":
            extra = "ERROR " + s.error[:40]
        label = ("  " * d + s.name.replace("execute_tool ", "tool ").replace("invoke_agent ", "agent "))[:30]
        lines.append(f"{label:30} |{bar:<{width}}| {s.ms:7,.0f} ms  {extra}")
    return "\n".join(lines)


def render(spans: List[Span], title: str = "") -> str:
    s = summarize(spans)
    out = [title] if title else []
    out.append(waterfall(spans))
    out.append(f"\nwall {s['wall_ms'] / 1000:.2f} s | model {s['llm_ms'] / 1000:.2f} s in {s['llm_calls']} calls | "
               f"tools {s['tool_ms'] / 1000:.2f} s in {s['tool_calls']} calls | {s['errors']} error(s) | "
               f"{s['input_tokens']:,} in + {s['output_tokens']:,} out tokens | ${s['cost']:.4f} (illustrative)")
    fs = findings(spans)
    if fs:
        out.append("\nFindings:")
        out.extend(f"  [{f['rule']}] {f['detail']}" for f in fs)
    return "\n".join(out)
