"""Show the waterfall and findings for any saved trace (OTLP JSON).

    python view.py results/trace-offline-naive.json
    python view.py my-trace.json --html timeline.html
"""
import argparse

from tracer.html import to_html
from tracer.report import render
from tracer.trace import load

p = argparse.ArgumentParser()
p.add_argument("trace")
p.add_argument("--html", help="also write an HTML timeline here")
a = p.parse_args()
spans = load(a.trace)
print(render(spans, title=a.trace + "\n"))
if a.html:
    print(f"\nTimeline: {to_html(spans, a.html, title=a.trace)}")
