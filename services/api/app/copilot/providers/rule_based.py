"""Deterministic assistant used when no LLM is configured (LLM_PROVIDER=none). It is NOT AI: it routes the question to
one tool by keywords (English / Hindi / Hinglish) and formats the tool's numbers with fixed templates. The UI labels
it accordingly."""

from __future__ import annotations

import json
import re
from typing import Any

from app.copilot.providers.base import ProviderError, ToolCall, ToolOutcome, ToolSpec, Turn, Usage

INTENTS: list[tuple[str, list[str]]] = [
    (
        "run_price_scenario",
        [
            r"price.*(se|from).*(kar|to)",
            r"(daam|keemat|price).*(badh|increase|change|kar doon|karu)",
            r"₹\s?\d+.*(se|to).*₹?\s?\d+",
        ],
    ),
    (
        "generate_purchase_recommendation",
        [
            r"purchase",
            r"kharid",
            r"order kar",
            r"kya order",
            r"reorder",
            r"budget",
            r"kya mangw",
            r"what should i buy",
            r"buy",
        ],
    ),
    ("get_supplier_comparison", [r"supplier", r"rate.*(increase|badh)", r"vendor"]),
    ("get_demand_forecast", [r"forecast", r"demand", r"agle", r"next week", r"aane wal", r"kal kitn", r"predict"]),
    ("generate_business_report", [r"report", r"monthly", r"mahine"]),
    ("get_product_profitability", [r"profit", r"munaf", r"margin", r"loss", r"nuksan"]),
    ("get_business_expenses", [r"expense", r"kharch", r"kharcha", r"rent", r"bill"]),
    ("get_inventory_status", [r"stock", r"inventory", r"maal", r"khatam", r"expir", r"out of"]),
    ("get_promotion_performance", [r"offer", r"promotion", r"discount", r"scheme"]),
    ("get_sales_summary", [r"sale", r"bikri", r"bikr", r"kamai", r"revenue", r"kyun kam", r"why.*(drop|down|low)"]),
]


def detect(text: str) -> tuple[str | None, dict]:
    t = text.lower()
    for name, pats in INTENTS:
        if any(re.search(p, t) for p in pats):
            return name, _args(name, t)
    return None, {}


def _args(name: str, t: str) -> dict:
    nums = [n.replace(",", "") for n in re.findall(r"₹?\s?(\d[\d,]*(?:\.\d+)?)", t)]
    if name == "generate_purchase_recommendation" and nums and ("budget" in t or "₹" in t):
        return {"budget": nums[-1]}
    if name == "run_price_scenario" and len(nums) >= 2:
        m = re.search(r"([a-zऀ-ॿ][a-zऀ-ॿ ]{1,40}?)\s+(ki|ka|ke)?\s*(price|daam|keemat)", t)
        product = m.group(1).strip() if m else re.sub(r"[\d₹,.]+|price|se|to|kar|doon|from|change|\?", " ", t).strip()
        return {"product_name": product.split("  ")[0][:60] or "item", "new_price": nums[1]}
    if name == "get_product_profitability" and ("loss" in t or "nuksan" in t):
        return {"order": "loss_making"}
    if name == "get_inventory_status" and "expir" in t:
        return {"focus": "expiring"}
    return {}


class RuleBasedProvider:
    name = "rule_based"
    model = "rule-based-router-v1"
    is_ai = False

    def start(self, history: list[tuple[str, str]], user_text: str) -> list[Any]:
        return [{"role": "user", "content": user_text}]

    def respond(self, system: str, messages: list[Any], tools: list[ToolSpec]) -> Turn:
        allowed = {t.name for t in tools}
        last = messages[-1]
        if last["role"] == "user":
            name, args = detect(last["content"])
            if name is None or name not in allowed:
                return Turn(text=HELP, tool_calls=[], stop_reason="end_turn", model=self.model)
            return Turn(
                text="", tool_calls=[ToolCall(id="rb-1", name=name, input=args)], stop_reason="tool_use", model=self.model
            )
        outcome: ToolOutcome = last["outcomes"][0]
        return Turn(text=render(outcome), tool_calls=[], stop_reason="end_turn", model=self.model)

    def append_turn(self, messages: list[Any], turn: Turn, outcomes: list[ToolOutcome]) -> None:
        messages.append({"role": "tools", "outcomes": outcomes})

    def extract_json(self, system: str, content_blocks: list[dict], schema: dict) -> tuple[dict, Usage, str]:
        raise ProviderError(
            "Document extraction from PDFs/images needs an AI provider (set LLM_PROVIDER and LLM_MODEL). "
            "Enter the values manually or upload a CSV/Excel file.",
            kind="not_configured",
        )


HELP = (
    "I'm the built-in assistant (rule-based, no AI model configured). I can answer: sales summary "
    '("pichhle hafte ki sales"), profitable products, stock status, what to purchase (with a ₹ budget), supplier '
    'rate increases, demand forecast, expenses, monthly report, and price what-ifs ("Burger 120 se 130").'
)


def _fmt(d: dict, keys: list[str]) -> str:
    return ", ".join(f"{k.replace('_', ' ')}: {d[k]}" for k in keys if k in d and d[k] is not None)


def render(o: ToolOutcome) -> str:
    data = json.loads(o.content)
    if o.is_error or "error" in data:
        msg = data.get("message") or data.get("error")
        alts = data.get("did_you_mean")
        return f"Could not answer: {msg}" + (f" Did you mean: {', '.join(alts)}?" if alts else "")
    n = o.call.name
    if n == "get_sales_summary":
        c, p = data["current"], data["previous_period"]
        lines = [
            f"Sales {data['period']['start']} to {data['period']['end']}: "
            + _fmt(c, ["bills", "net_sales", "gross_profit", "avg_bill_value"]),
            "Previous period: " + _fmt(p, ["bills", "net_sales", "gross_profit"]),
        ]
        dec = [m for m in data["biggest_decreases"] if m["change"].startswith("-")][:3]
        if dec:
            lines.append("Biggest drops: " + "; ".join(f"{m['name']} ({m['change']})" for m in dec))
        return "\n".join(lines)
    if n == "generate_purchase_recommendation":
        if not data["items"]:
            return "Nothing needs to be ordered right now."
        return (
            "Suggested purchases:\n"
            + "\n".join(
                f"- {i['name']}: {i['order_qty']} {i['unit']} from {i['supplier'] or 'any supplier'}"
                f" (≈₹{i['est_cost'] or '?'}; {i['urgency'].replace('_', ' ')}). {i['calculation'][0]}"
                for i in data["items"][:10]
            )
            + f"\nTotal ≈₹{data['total_cost_within_budget']}. Nothing is ordered until you approve."
        )
    if n == "get_product_profitability":
        return "Products by gross profit:\n" + "\n".join(
            f"- {i['name']}: profit ₹{i['gross_profit']} on sales ₹{i['net_sales']} (margin {i['margin_pct']}%)"
            for i in data["items"]
        )
    if n == "run_price_scenario":
        lines = [
            f"{data['name']}: ₹{data['current_price']} → ₹{data['new_price']}. Contribution per unit "
            f"₹{data['unit_contribution_current']} → ₹{data['unit_contribution_new']}.",
            data["breakeven_explanation"],
        ]
        lines += [
            f"- If demand elasticity is {s['elasticity']} ({s['basis']}): contribution change ₹{s['change_vs_current']}"
            for s in data["scenarios"]
        ]
        return "\n".join(lines)
    if n == "get_demand_forecast":
        if "product" in data:
            return f"Forecast for {data['product']['name']}:\n" + "\n".join(
                f"- {d['date']}: {d['units']} {data['product']['unit']}" for d in data["product"]["daily"]
            )
        return "Expected net sales (estimate):\n" + "\n".join(
            f"- {d['date']}: ₹{d['predicted']}" + (f" (range ₹{d['range'][0]}–₹{d['range'][1]})" if d["range"] else "")
            for d in data["net_sales"]
        )
    return (
        "Here is what I found:\n"
        + json.dumps({k: v for k, v in data.items() if k != "source"}, ensure_ascii=False, indent=1)[:3000]
    )
