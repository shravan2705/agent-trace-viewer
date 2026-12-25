import json
import tempfile
import unittest
from pathlib import Path

import compare
from demo.agent import traced_run
from demo.llm import ClaudeBrain
from demo.offline import ScriptedAgent
from demo.tools import ShopTools
from tracer.html import to_html
from tracer.report import findings, render, summarize
from tracer.trace import Tracer, VirtualClock, load

TMP = Path(tempfile.mkdtemp())


def run(style, parallel, timeout):
    tracer = Tracer("order-support", clock=VirtualClock(), seed=7)
    r = traced_run(ScriptedAgent(style), tracer, ShopTools(timeout_ms=timeout), parallel=parallel)
    return tracer, r


class TracerTest(unittest.TestCase):
    def test_nesting_errors_and_otlp_round_trip(self):
        clock = VirtualClock()
        t = Tracer("svc", clock=clock, seed=1)
        with t.span("root", "agent"):
            with t.span("chat m", "llm", **{"gen_ai.usage.input_tokens": 10}):
                clock.advance(250)
            with self.assertRaises(ValueError):
                with t.span("execute_tool x", "tool", **{"gen_ai.tool.name": "x"}):
                    clock.advance(50)
                    raise ValueError("boom")
        root = next(s for s in t.spans if s.name == "root")
        self.assertTrue(all(s.parent_id == root.span_id for s in t.spans if s is not root))
        back = load(t.save(TMP / "t.json"))
        self.assertEqual([(s.name, s.kind, round(s.ms), s.status) for s in back],
                         [("root", "agent", 300, "ok"), ("chat m", "llm", 250, "ok"), ("execute_tool x", "tool", 50, "error")])
        self.assertEqual(back[1].attrs["gen_ai.usage.input_tokens"], 10)
        self.assertEqual(back[2].error, "ValueError: boom")
        otlp = json.loads((TMP / "t.json").read_text())
        self.assertEqual(otlp["resourceSpans"][0]["resource"]["attributes"][0]["value"]["stringValue"], "svc")

    def test_load_infers_kind_from_genai_attributes(self):
        doc = {"resourceSpans": [{"scopeSpans": [{"spans": [
            {"traceId": "a", "spanId": "1", "name": "chat", "startTimeUnixNano": "0", "endTimeUnixNano": "1000000",
             "attributes": [{"key": "gen_ai.request.model", "value": {"stringValue": "m"}}]},
            {"traceId": "a", "spanId": "2", "parentSpanId": "1", "name": "t", "startTimeUnixNano": "0",
             "endTimeUnixNano": "1", "attributes": [{"key": "gen_ai.tool.name", "value": {"stringValue": "x"}}]}]}]}]}
        (TMP / "other.json").write_text(json.dumps(doc))
        self.assertEqual([s.kind for s in load(TMP / "other.json")], ["llm", "tool"])


class AgentTraceTest(unittest.TestCase):
    def test_naive_run_findings(self):
        tracer, r = run("naive", False, 3000)
        self.assertEqual(len(r["refunds"]), 1)
        rules = [f["rule"] for f in findings(tracer.spans)]
        for rule in ["retry-after-error", "repeated-call", "one-tool-per-turn", "large-tool-result", "context-growth"]:
            self.assertIn(rule, rules)
        s = summarize(tracer.spans)
        self.assertEqual((s["llm_calls"], s["tool_calls"], s["errors"]), (7, 6, 1))
        self.assertEqual(round(s["tool_ms"]), 3000 + 180 + 950 + 120 + 120 + 400)

    def test_tuned_is_faster_and_cheaper_with_same_outcome(self):
        naive, rn = run("naive", False, 3000)
        tuned, rt = run("tuned", True, 800)
        self.assertEqual(rn["refunds"], rt["refunds"])
        a, b = summarize(naive.spans), summarize(tuned.spans)
        self.assertLess(b["wall_ms"], a["wall_ms"] * 0.7)
        self.assertLess(b["input_tokens"], a["input_tokens"] * 0.3)
        # parallel calls in one turn share a start time
        first = [s for s in tuned.spans if s.kind == "tool" and s.attrs["agent.turn"] == 1]
        self.assertEqual(len({s.start for s in first}), 1)

    def test_serial_tools_rule(self):
        tracer, _ = run("tuned", False, 800)          # tuned plan, but tools forced to run one by one
        f = [x for x in findings(tracer.spans) if x["rule"] == "serial-tools"]
        self.assertEqual(len(f), 1)
        self.assertEqual(round(f[0]["saving_ms"]), 180 + 120)

    def test_runs_are_repeatable_and_reports_render(self):
        t1, _ = run("naive", False, 3000)
        t2, _ = run("naive", False, 3000)
        self.assertEqual(t1.to_otlp(), t2.to_otlp())
        text = render(t1.spans)
        self.assertIn("tool track_shipment", text)
        self.assertIn("ERROR", text)
        page = to_html(t1.spans, TMP / "t.html").read_text()
        self.assertIn("retry-after-error", page)
        self.assertNotIn("<script", page)

    def test_compare(self):
        a, _ = run("naive", False, 3000)
        b, _ = run("tuned", True, 800)
        text, sa, sb = compare.compare(a.save(TMP / "a.json"), b.save(TMP / "b.json"))
        self.assertIn("fixed: context-growth, large-tool-result, one-tool-per-turn, repeated-call", text)
        self.assertIn("still open: retry-after-error", text)


class LiveShapeTest(unittest.TestCase):
    def test_real_usage_is_recorded(self):
        try:
            import anthropic
        except ImportError:
            self.skipTest("anthropic not installed")
        try:
            import httpx2 as httpx     # anthropic 1.0 and later
        except ImportError:
            import httpx               # anthropic 0.x, the last to support Python 3.9
        replies = [
            {"stop_reason": "tool_use", "usage": {"input_tokens": 900, "output_tokens": 60}, "content": [
                {"type": "tool_use", "id": "toolu_1", "name": "lookup_order", "input": {"order_id": "A1042"}},
                {"type": "tool_use", "id": "toolu_2", "name": "lookup_order", "input": {"order_id": "Z9"}}]},
            {"stop_reason": "end_turn", "usage": {"input_tokens": 1200, "output_tokens": 40},
             "content": [{"type": "text", "text": "Checked."}]},
        ]
        sent = []

        def handler(req):
            sent.append(json.loads(req.content))
            body = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                    "stop_sequence": None, **replies[len(sent) - 1]}
            return httpx.Response(200, json=body)

        client = anthropic.Anthropic(api_key="t", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
        tracer = Tracer(clock=VirtualClock(), seed=3)
        r = traced_run(ClaudeBrain(client=client), tracer, parallel=True)
        self.assertEqual(r["answer"], "Checked.")
        llm = [s for s in tracer.spans if s.kind == "llm"]
        self.assertEqual([s.attrs["gen_ai.usage.input_tokens"] for s in llm], [900, 1200])
        self.assertEqual(llm[0].attrs["gen_ai.request.model"], "claude-opus-5-5")
        self.assertEqual([x["is_error"] for x in sent[1]["messages"][2]["content"]], [False, True])
        self.assertEqual(summarize(tracer.spans)["errors"], 1)


if __name__ == "__main__":
    unittest.main()
