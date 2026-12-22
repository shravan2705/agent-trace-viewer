"""Made-up order-support tools with realistic latency and one flaky dependency.

Offline, each tool 'takes' a fixed time on the virtual clock. The shipping API times out on its first
call in every run, so the trace has an error and a retry to find.
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

TOOLS: List[Dict[str, Any]] = [
    {"name": "lookup_order", "description": "Order details: items, amounts, shipping method, tracking number.",
     "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}},
    {"name": "track_shipment",
     "description": ("Carrier tracking. detail='summary' returns status and dates only; 'full' adds every scan event "
                     "(large)."),
     "input_schema": {"type": "object", "properties": {
         "tracking_number": {"type": "string"},
         "detail": {"type": "string", "enum": ["summary", "full"]}}, "required": ["tracking_number"]}},
    {"name": "get_refund_policy", "description": "The refund policy text for a topic, e.g. 'late delivery'.",
     "input_schema": {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]}},
    {"name": "issue_refund", "description": "Refund an amount on an order (simulated in this demo).",
     "input_schema": {"type": "object", "properties": {
         "order_id": {"type": "string"}, "amount": {"type": "number"}, "reason": {"type": "string"}},
         "required": ["order_id", "amount", "reason"]}},
]

ORDER = {"order_id": "A1042", "items": [{"sku": "LAMP-02", "name": "Desk lamp", "price": 39.00}],
         "shipping": {"method": "express", "paid": 12.99, "carrier": "ExampleShip", "tracking_number": "EX123456789",
                      "promised_by": "2026-12-10"}, "status": "shipped"}
POLICY = {"late delivery": "If an express order arrives more than 3 days after the promised date, refund the "
                           "shipping fee in full. Product refunds follow the 30-day returns policy."}
LATENCY_MS = {"lookup_order": 180, "track_shipment": 950, "get_refund_policy": 120, "issue_refund": 400}


class ToolTimeout(Exception):
    pass


class ShopTools:
    def __init__(self, timeout_ms: float = 3000):
        self.timeout_ms = timeout_ms
        self.calls = {"track_shipment": 0}
        self.refunds: List[Dict[str, Any]] = []

    def run(self, name: str, args: Dict[str, Any]) -> Tuple[str, float]:
        """Return (result text, simulated latency in ms). Raises ToolTimeout or KeyError."""
        if name == "lookup_order":
            if args["order_id"] != ORDER["order_id"]:
                raise KeyError(f"no order {args['order_id']}")
            return json.dumps(ORDER), LATENCY_MS[name]
        if name == "track_shipment":
            self.calls["track_shipment"] += 1
            if self.calls["track_shipment"] == 1:        # the carrier API hangs on the first call
                raise ToolTimeout(f"carrier API did not answer within {self.timeout_ms:.0f} ms")
            summary = {"tracking_number": args["tracking_number"], "status": "in transit: delayed at hub",
                       "promised_by": "2026-12-10", "estimated_delivery": "2026-12-15", "days_late": 5}
            if args.get("detail", "full") == "full":
                summary["events"] = [{"time": f"2026-12-{8 + i // 12:02d}T{(i * 2) % 24:02d}:00:00Z",
                                      "location": f"Hub {chr(65 + i % 6)}", "code": f"SCAN-{100 + i}",
                                      "note": "Package scanned at sorting facility; awaiting onward transport"}
                                     for i in range(48)]
            return json.dumps(summary), LATENCY_MS[name]
        if name == "get_refund_policy":
            return POLICY.get(args["topic"].lower(), "No specific policy; escalate to a human."), LATENCY_MS[name]
        if name == "issue_refund":
            self.refunds.append(dict(args))
            return json.dumps({"refund_id": f"RF-{len(self.refunds):04d}", "status": "issued", **args}), LATENCY_MS[name]
        raise KeyError(f"unknown tool {name}")
