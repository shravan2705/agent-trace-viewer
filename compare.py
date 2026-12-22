"""Compare two traces of the same task: did the change make the agent faster and cheaper?

    python compare.py results/trace-offline-naive.json results/trace-offline-tuned.json
"""
import argparse

from tracer.report import findings, summarize
from tracer.trace import load

ROWS = [("wall time (s)", "wall_ms", 1000), ("model calls", "llm_calls", 1), ("tool calls", "tool_calls", 1),
        ("model time (s)", "llm_ms", 1000), ("tool time (s)", "tool_ms", 1000), ("errors", "errors", 1),
        ("input tokens", "input_tokens", 1), ("output tokens", "output_tokens", 1), ("cost (USD, illustrative)", "cost", 1)]


def compare(a_path, b_path):
    a, b = load(a_path), load(b_path)
    sa, sb = summarize(a), summarize(b)
    lines = [f"{'':26} {'before':>10} {'after':>10} {'change':>8}"]
    for label, k, div in ROWS:
        x, y = sa[k] / div, sb[k] / div
        fmt = "{:,.4f}" if k == "cost" else "{:,.2f}" if div > 1 else "{:,.0f}"
        ch = f"{(y - x) / x:+.0%}" if x else "n/a"
        lines.append(f"{label:26} {fmt.format(x):>10} {fmt.format(y):>10} {ch:>8}")
    fa = {f["rule"] for f in findings(a)}
    fb = {f["rule"] for f in findings(b)}
    lines.append(f"\nfixed: {', '.join(sorted(fa - fb)) or 'none'}")
    lines.append(f"still open: {', '.join(sorted(fa & fb)) or 'none'}")
    lines.append(f"new: {', '.join(sorted(fb - fa)) or 'none'}")
    return "\n".join(lines), sa, sb


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("before")
    p.add_argument("after")
    a = p.parse_args()
    print(compare(a.before, a.after)[0])
