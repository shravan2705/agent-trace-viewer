"""Write a trace as one self-contained HTML timeline (no scripts from the internet)."""
from __future__ import annotations

import html
from pathlib import Path
from typing import List

from .report import findings, summarize
from .trace import Span

COLORS = {"agent": "#94a3b8", "llm": "#6366f1", "tool": "#14b8a6"}


def to_html(spans: List[Span], path, title: str = "agent trace") -> Path:
    root = min(spans, key=lambda s: (s.start, -s.end))
    total = (root.end - root.start) or 1e-9
    rows = []
    for s in sorted(spans, key=lambda s: (s.start, -s.end, s.kind != "llm")):
        left = (s.start - root.start) / total * 100
        w = max(0.4, (s.end - s.start) / total * 100)
        color = "#ef4444" if s.status == "error" else COLORS[s.kind]
        tip = "\n".join([s.name, f"{s.ms:,.0f} ms"] + [f"{k} = {v}" for k, v in s.attrs.items()] +
                        ([f"error: {s.error}"] if s.error else []))
        rows.append(f'<div class="row"><div class="name">{html.escape(s.name)}</div><div class="track">'
                    f'<div class="bar" style="left:{left:.2f}%;width:{w:.2f}%;background:{color}" '
                    f'title="{html.escape(tip)}"></div></div><div class="ms">{s.ms:,.0f} ms</div></div>')
    sm = summarize(spans)
    fs = "".join(f"<li><b>{html.escape(f['rule'])}</b>: {html.escape(f['detail'])}</li>" for f in findings(spans))
    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body{{font:14px system-ui,sans-serif;margin:24px;color:#0f172a;background:#fff}}
h1{{font-size:18px}} .stats{{color:#475569;margin-bottom:16px}}
.row{{display:grid;grid-template-columns:240px 1fr 90px;align-items:center;gap:8px;height:24px}}
.name{{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-family:ui-monospace,monospace;font-size:12px}}
.track{{position:relative;height:14px;background:#f1f5f9;border-radius:3px}}
.bar{{position:absolute;top:0;height:14px;border-radius:3px}} .ms{{text-align:right;font-variant-numeric:tabular-nums}}
.legend span{{display:inline-block;width:10px;height:10px;margin:0 4px 0 12px;border-radius:2px}}
li{{margin:4px 0}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<div class="stats">wall {sm['wall_ms'] / 1000:.2f} s · {sm['llm_calls']} model calls · {sm['tool_calls']} tool calls ·
{sm['errors']} error(s) · {sm['input_tokens']:,} input / {sm['output_tokens']:,} output tokens
<span class="legend"><span style="background:#6366f1"></span>model<span style="background:#14b8a6"></span>tool
<span style="background:#ef4444"></span>error</span></div>
{''.join(rows)}
<h2 style="font-size:16px;margin-top:24px">Findings</h2><ul>{fs or '<li>none</li>'}</ul>
<p style="color:#64748b">Hover a bar for its attributes.</p>
</body></html>"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc)
    return path
