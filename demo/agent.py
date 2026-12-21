"""The order-support agent, instrumented: every model call and tool call becomes a span.

The instrumentation is a few lines around the normal tool loop. Copy `traced_run` into your own agent,
or wrap your brain and tool executor the same way.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from tracer.trace import Tracer, VirtualClock

from .tools import TOOLS, ShopTools, ToolTimeout

SYSTEM = ("You are an order-support agent for an online shop. Use the tools to check facts before acting. "
          "Refund only what the policy allows, then tell the customer what you did in two sentences.")
QUESTION = "My order A1042 still hasn't arrived and I paid for express shipping. Can you sort it out?"


def _tokens(obj: Any) -> int:
    """Rough token count (4 characters per token) for the offline brain, which has no real usage numbers."""
    return max(1, len(obj if isinstance(obj, str) else json.dumps(obj)) // 4)


def traced_run(brain, tracer: Tracer, tools: Optional[ShopTools] = None, parallel: bool = False,
               question: str = QUESTION, max_turns: int = 10) -> Dict[str, Any]:
    tools = tools or ShopTools()
    virtual = isinstance(tracer.clock, VirtualClock)
    wait = tracer.clock.advance if virtual else (lambda ms: time.sleep(ms / 1000))
    messages: List[Dict[str, Any]] = [{"role": "user", "content": question}]
    model = getattr(brain, "model", "unknown")
    answer = ""
    with tracer.span("invoke_agent order-support", "agent", **{
            "gen_ai.operation.name": "invoke_agent", "gen_ai.agent.name": "order-support",
            "agent.parallel_tools": parallel}) as root:
        for turn in range(1, max_turns + 1):
            with tracer.span(f"chat {model}", "llm", **{"gen_ai.operation.name": "chat",
                                                         "gen_ai.request.model": model, "agent.turn": turn}) as s:
                reply = brain.respond(SYSTEM, messages, TOOLS)
                usage = reply.get("usage") or {"input_tokens": _tokens([SYSTEM, TOOLS, messages]),
                                               "output_tokens": _tokens(reply["content"])}
                if virtual:     # simulated model latency: fixed overhead + reading + writing
                    wait(350 + 0.04 * usage["input_tokens"] + 12 * usage["output_tokens"])
                s.attrs.update({"gen_ai.usage.input_tokens": usage["input_tokens"],
                                "gen_ai.usage.output_tokens": usage["output_tokens"],
                                "gen_ai.response.finish_reasons": reply["stop_reason"]})
            messages.append({"role": "assistant", "content": reply["content"]})
            calls = [b for b in reply["content"] if b["type"] == "tool_use"]
            if reply["stop_reason"] != "tool_use":
                answer = "\n".join(b["text"] for b in reply["content"] if b["type"] == "text")
                break
            results = []
            t0 = tracer.clock()
            longest = 0.0
            for c in calls:
                start = t0 if parallel else tracer.clock()
                try:
                    out, ms = tools.run(c["name"], c["input"])
                    err = ""
                except ToolTimeout as exc:
                    out, ms, err = f"Error: {exc}", tools.timeout_ms, str(exc)
                except KeyError as exc:
                    out, ms, err = f"Error: {exc}", 20.0, str(exc)
                if not parallel:
                    wait(ms)
                longest = max(longest, ms)
                end = start + ms / 1000
                tracer.record(f"execute_tool {c['name']}", "tool", start, end, "error" if err else "ok", err, **{
                    "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": c["name"],
                    "gen_ai.tool.call.id": c["id"], "gen_ai.tool.call.arguments": json.dumps(c["input"], sort_keys=True),
                    "agent.turn": turn, "agent.result_tokens": _tokens(out)})
                results.append({"type": "tool_result", "tool_use_id": c["id"], "content": out, "is_error": bool(err)})
            if parallel:
                wait(longest)
            messages.append({"role": "user", "content": results})
        root.attrs["agent.turns"] = turn
    return {"answer": answer, "turns": turn, "refunds": tools.refunds, "messages": messages}
