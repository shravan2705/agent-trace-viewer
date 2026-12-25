# agent-trace-viewer: see where your AI agent spends time, tokens and money

[![ci](https://github.com/shravan2705/agent-trace-viewer/actions/workflows/ci.yml/badge.svg)](https://github.com/shravan2705/agent-trace-viewer/actions/workflows/ci.yml)

An agent that "works" can still be slow and expensive: it waits out a 3-second timeout, re-reads a policy
it already has, drags a 2,000-token tool result through every later call, and takes seven model turns for a
job that needs four. You can't see any of that in the final answer. You can see it in a **trace**.

This project:

- **instruments an agent loop** so every model call and tool call becomes a span, using the
  OpenTelemetry **GenAI semantic conventions** (`gen_ai.request.model`, `gen_ai.usage.input_tokens`,
  `gen_ai.tool.name`, ...), exported as **OTLP JSON** that Jaeger, Grafana Tempo, Honeycomb or any OTLP collector can ingest;
- draws a **waterfall** in the terminal and a self-contained **HTML timeline**;
- runs **rules that find waste** (retries, repeated calls, serial tools, oversized tool results, context growth);
- **compares two traces**, so you can prove a change made the agent faster and cheaper.

Python standard library only. Runs offline with simulated time (instant and repeatable); `--live` lets Claude drive the agent.

![HTML timeline of the naive agent run](docs/timeline-naive.jpg)

<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 600px)" srcset="docs/flow-dark-narrow.svg">
  <source media="(max-width: 600px)" srcset="docs/flow-light-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.svg">
  <img src="docs/flow-light.svg" width="100%" alt="Every model call and tool call in an agent run becomes an OpenTelemetry span. Rules find waste in the trace, a timeline shows it, and the fix is proven by comparing two traces.">
</picture>

---

## Quick start

You need Python 3.9 or newer. Nothing to install for the offline mode.

```bash
git clone https://github.com/shravan2705/agent-trace-viewer
cd agent-trace-viewer

python3 run_agent.py                           # naive agent, then tuned agent: waterfalls + findings
python3 compare.py results/trace-offline-naive.json results/trace-offline-tuned.json
python3 view.py results/trace-offline-naive.json --html timeline.html
python3 -m unittest discover -s tests -v       # 8 tests
```

The demo agent handles a **made-up** support request: *"My order A1042 still hasn't arrived and I paid for
express shipping."* It looks up the order, tracks the parcel (the carrier API times out on the first call),
reads the refund policy and refunds the shipping fee. Tools are simulated.

## Real output

### The naive agent

`python3 run_agent.py --style naive`:

```text
agent order-support            |────────────────────────────────────────────────|  11,625 ms
  chat offline-naive           |███                                             |     820 ms     341 in   38 out
  tool lookup_order            |   ▒                                            |     180 ms
  chat offline-naive           |    ████                                        |     898 ms     490 in   44 out
  tool track_shipment          |       xxxxxxxxxxxxx                            |   3,000 ms  ERROR carrier API did not answer within 3000 m
  chat offline-naive           |                    ████                        |     937 ms     584 in   47 out
  tool track_shipment          |                        ▒▒▒▒                    |     950 ms
  chat offline-naive           |                            ████                |     950 ms   2,697 in   41 out
  tool get_refund_policy       |                               ▒                |     120 ms
  chat offline-naive           |                                █████           |   1,015 ms   2,814 in   46 out
  tool get_refund_policy       |                                    ▒           |     120 ms
  chat offline-naive           |                                     █████      |   1,079 ms   2,937 in   51 out
  tool issue_refund            |                                         ▒▒     |     400 ms
  chat offline-naive           |                                           █████|   1,156 ms   3,062 in   57 out

wall 11.62 s | model 6.85 s in 7 calls | tools 4.77 s in 6 calls | 1 error(s) | 12,925 in + 324 out tokens | $0.0727 (illustrative)

Findings:
  [retry-after-error] track_shipment failed after 3,000 ms (carrier API did not answer within 3000 ms) and was retried. ...
  [repeated-call] get_refund_policy({"topic": "late delivery"}) was already answered at turn 4; the repeat at turn 5 cost 120 ms plus a model turn.
  [one-tool-per-turn] every one of 6 tool turns called exactly one tool, so each needed its own model call. ...
  [large-tool-result] track_shipment returned ~1,829 tokens, re-sent in 4 later model call(s) (~7,316 input tokens). Ask for a summary or trim the payload.
  [context-growth] input tokens per model call: 341 → 490 → 584 → 2,697 → 2,814 → 2,937 → 3,062 (9.0x). Every turn re-reads the whole history.
```

### The tuned agent, and the proof

<picture>
  <source media="(prefers-color-scheme: dark) and (max-width: 600px)" srcset="docs/results-dark-narrow.svg">
  <source media="(max-width: 600px)" srcset="docs/results-light-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="docs/results-dark.svg">
  <img src="docs/results-light.svg" width="100%" alt="Wall time falls from 11.62 to 6.91 seconds, input tokens from 12,925 to 2,688 and model calls from 7 to 4.">
</picture>

The tuned agent applies each finding: it asks for the order, policy and tracking **in one turn** (run in
parallel), asks the carrier for a **summary** instead of 48 scan events, doesn't re-read the policy, and uses
an **800 ms timeout** instead of 3 s. Same answer, same refund.

`python3 compare.py results/trace-offline-naive.json results/trace-offline-tuned.json`:

```text
                               before      after   change
wall time (s)                   11.62       6.91     -41%
model calls                         7          4     -43%
tool calls                          6          5     -17%
model time (s)                   6.85       4.76     -31%
tool time (s)                    4.77       2.45     -49%
errors                              1          1      +0%
input tokens                   12,925      2,688     -79%
output tokens                     324        271     -16%
cost (USD, illustrative)       0.0727     0.0202     -72%

fixed: context-growth, large-tool-result, one-tool-per-turn, repeated-call
still open: retry-after-error
```

The carrier still times out once (that's the dependency's fault), but now it costs 800 ms, not 3,000.

## Use Claude (`--live`)

```bash
pip install -r requirements.txt     # the anthropic SDK, only needed for --live
ant auth login                      # or: export ANTHROPIC_API_KEY=...  (ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)
python3 run_agent.py --live
```

This calls the Claude API, which is billed to your account.

## What the rules look for

| Rule | Signal in the trace | Typical fix |
|---|---|---|
| `retry-after-error` | a tool span with error status, then the same call succeeding | shorter timeout, backoff, or a fallback |
| `repeated-call` | same tool + same arguments twice in one run | tell the model the answer is already in context; memoize the tool |
| `serial-tools` | tool calls from one model turn running back to back | execute a turn's tool calls concurrently |
| `one-tool-per-turn` | every turn calls exactly one tool | prompt for independent lookups together; enable parallel tool use |
| `large-tool-result` | a tool result over 1,000 tokens, multiplied by the later model calls that carry it | summary modes, field selection, trimming |
| `context-growth` | input tokens per model call grow more than 3x | trim history, compact old tool results, prompt caching |
| `dominant-span` | one span over half the run | look there first |

They're plain functions over spans (`tracer/report.py`), so they work on any trace that carries the GenAI attributes.

## Instrumenting your own agent

The tracer is about 150 lines with no dependencies. The pattern:

```python
from tracer.trace import Tracer

tracer = Tracer(service="my-agent")
with tracer.span("invoke_agent my-agent", "agent"):
    while True:
        with tracer.span(f"chat {model}", "llm", **{"gen_ai.request.model": model}) as s:
            resp = client.messages.create(...)
            s.attrs["gen_ai.usage.input_tokens"] = resp.usage.input_tokens
            s.attrs["gen_ai.usage.output_tokens"] = resp.usage.output_tokens
        ...
        with tracer.span(f"execute_tool {name}", "tool", **{"gen_ai.tool.name": name}):
            result = run_tool(name, args)          # an exception marks the span as an error
tracer.save("trace.json")                          # OTLP JSON
```

`demo/agent.py` is a complete example, including concurrent tool calls recorded with explicit start and end times.
To send traces to a collector instead of a file, POST the same JSON to its OTLP/HTTP endpoint (`/v1/traces`).

## Project layout

```
tracer/
  trace.py     Tracer, spans, OTLP JSON export and import, a virtual clock for repeatable runs
  report.py    summary, findings rules, terminal waterfall
  html.py      self-contained HTML timeline (no external scripts)
demo/
  agent.py     the order-support agent loop, instrumented
  tools.py     made-up shop tools with latency and a flaky carrier API
  offline.py   scripted "naive" and "tuned" agents
  llm.py       Claude (claude-opus-5-5, adaptive thinking); real token usage goes on the spans
run_agent.py   run the agent(s), write traces and timelines to results/
view.py        waterfall + findings for any saved trace
compare.py     before/after table for two traces
tests/         8 tests, including a mocked Claude API round trip
```

Offline numbers come from a simulated clock: model latency is 350 ms plus a per-token cost, tool latencies are
fixed, and token counts are estimated from the message size. With `--live`, model timings and token counts are
real (tools are still simulated). Prices are illustrative.

## License

MIT
