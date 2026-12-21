"""Run the order-support agent with tracing, then show the waterfall and the findings.

    python run_agent.py                  # naive then tuned agent, offline (simulated time)
    python run_agent.py --style naive
    python run_agent.py --live           # Claude drives the agent, real timing for model calls
Traces are written as OTLP JSON to results/, plus a self-contained HTML timeline.
"""
import argparse
import time

from demo.agent import traced_run
from demo.llm import ClaudeBrain
from demo.offline import ScriptedAgent
from demo.tools import ShopTools
from tracer.html import to_html
from tracer.report import render
from tracer.trace import Tracer, VirtualClock

STYLES = {"naive": {"parallel": False, "timeout_ms": 3000}, "tuned": {"parallel": True, "timeout_ms": 800}}

p = argparse.ArgumentParser()
p.add_argument("--style", choices=["naive", "tuned", "both"], default="both")
p.add_argument("--live", action="store_true", help="Claude drives the agent (tools stay simulated)")
a = p.parse_args()

for style in (["naive", "tuned"] if a.style == "both" else [a.style]):
    cfg = STYLES[style]
    brain = ClaudeBrain() if a.live else ScriptedAgent(style)
    name = f"{'live' if a.live else 'offline'}-{style}"
    tracer = Tracer(service="order-support", clock=time.time if a.live else VirtualClock(), seed=None if a.live else 7)
    r = traced_run(brain, tracer, ShopTools(timeout_ms=cfg["timeout_ms"]), parallel=cfg["parallel"])
    path = tracer.save(f"results/trace-{name}.json")
    html = to_html(tracer.spans, f"results/trace-{name}.html", title=f"order-support ({name})")
    print(f"\n=== {name}: parallel tools {'on' if cfg['parallel'] else 'off'}, tool timeout {cfg['timeout_ms']} ms ===\n")
    print(render(tracer.spans))
    print(f"\nAgent: {r['answer']}\n\nTrace: {path}  Timeline: {html}")
