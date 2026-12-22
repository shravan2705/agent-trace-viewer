"""Two scripted stand-ins for the model, so the demo runs free and repeatably.

`naive` behaves like a typical first version of an agent: one tool per turn, asks for the full tracking
history, re-reads the policy, and waits out a long timeout. `tuned` does the same job the way the trace
tells you to: independent calls together, summaries instead of full payloads, no repeats.
Both read real tool results and finish with the same refund.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List

PLANS = {
    "naive": [
        [("lookup_order", {"order_id": "A1042"})],
        [("track_shipment", {"tracking_number": "EX123456789", "detail": "full"})],
        [("track_shipment", {"tracking_number": "EX123456789", "detail": "full"})],
        [("get_refund_policy", {"topic": "late delivery"})],
        [("get_refund_policy", {"topic": "late delivery"})],
        [("issue_refund", {"order_id": "A1042", "amount": 12.99, "reason": "express delivery 5 days late"})],
    ],
    "tuned": [
        [("lookup_order", {"order_id": "A1042"}), ("get_refund_policy", {"topic": "late delivery"}),
         ("track_shipment", {"tracking_number": "EX123456789", "detail": "summary"})],
        [("track_shipment", {"tracking_number": "EX123456789", "detail": "summary"})],
        [("issue_refund", {"order_id": "A1042", "amount": 12.99, "reason": "express delivery 5 days late"})],
    ],
}
SAY = {
    "naive": ["Let me look up the order.", "Now the tracking.", "That timed out; trying again.",
              "Checking the refund policy.", "Let me double-check the policy before refunding.", "Issuing the refund."],
    "tuned": ["Looking up the order, the policy and the tracking at once.", "Tracking timed out; retrying.",
              "5 days late on express: the policy says refund shipping."],
}


class ScriptedAgent:
    def __init__(self, style: str = "naive"):
        self.style, self.label, self.model = style, f"offline-{style}", f"offline-{style}"

    def respond(self, system: str, messages: List[Dict[str, Any]], tools) -> Dict[str, Any]:
        turn = sum(1 for m in messages if m["role"] == "assistant")
        plan = PLANS[self.style]
        if turn < len(plan):
            calls = plan[turn]
            return {"stop_reason": "tool_use", "content": [{"type": "text", "text": SAY[self.style][turn]}] + [
                {"type": "tool_use", "id": f"toolu_{turn}_{i}", "name": n, "input": a} for i, (n, a) in enumerate(calls)]}
        refund = self._find(messages, "RF-")
        return {"stop_reason": "end_turn", "content": [{"type": "text", "text": (
            "Your express order A1042 is 5 days late (promised 10 Dec, now expected 15 Dec), so under our "
            f"late-delivery policy I've refunded the $12.99 shipping fee ({refund}). The lamp itself is still on its way.")}]}

    @staticmethod
    def _find(messages, prefix: str) -> str:
        for m in reversed(messages):
            if isinstance(m["content"], list):
                for b in m["content"]:
                    if b.get("type") == "tool_result" and prefix in str(b.get("content")):
                        return json.loads(b["content"])["refund_id"]
        return "refund pending"
