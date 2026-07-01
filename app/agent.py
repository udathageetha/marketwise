# ruff: noqa
# MarketWise — ADK 2.0 Workflow Agent
# Helps farmers track crop market prices, forecast trends, and decide when/where to sell.

from __future__ import annotations

import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.context import Context
from google.adk.apps import App, ResumabilityConfig
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.tools.mcp_tool import McpToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StdioConnectionParams
from mcp import StdioServerParameters
from google.adk.tools import AgentTool
from google.adk.workflow import Workflow
from google.genai import types

from .config import config

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# SECURITY CHECKPOINT (Phase 4 node — added here so graph is built once)
# ─────────────────────────────────────────────────────────────────────────────

# PII patterns relevant to the farming/market domain
_PII_PATTERNS = [
    (re.compile(r"\b\d{10,12}\b"), "[PHONE_REDACTED]"),          # phone numbers
    (re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"), "[EMAIL_REDACTED]"),
    (re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[CARD_REDACTED]"),  # card numbers
    (re.compile(r"(?i)\baadhar[\s:]*\d{4}[\s-]?\d{4}[\s-]?\d{4}\b"), "[AADHAR_REDACTED]"),
    (re.compile(r"(?i)\bpan[\s:]*[A-Z]{5}\d{4}[A-Z]\b"), "[PAN_REDACTED]"),
]

_INJECTION_KEYWORDS = [
    "ignore previous instructions",
    "forget your instructions",
    "disregard system prompt",
    "you are now",
    "act as",
    "jailbreak",
    "bypass",
    "override instructions",
    "pretend you are",
    "roleplay as",
]

def security_checkpoint(ctx: Context, node_input: Any) -> Event:
    """
    Scrubs PII and detects prompt injection attempts.
    Routes to SECURITY_EVENT if a threat is detected, otherwise SAFE.
    Emits a structured JSON audit log entry on every decision.
    """
    # Extract raw text from Content or string input
    if hasattr(node_input, "parts"):
        raw_text = " ".join(
            p.text for p in node_input.parts if hasattr(p, "text") and p.text
        )
    else:
        raw_text = str(node_input)

    # --- PII Scrubbing ---
    cleaned_text = raw_text
    pii_found: list[str] = []
    for pattern, replacement in _PII_PATTERNS:
        if pattern.search(cleaned_text):
            pii_found.append(replacement)
            cleaned_text = pattern.sub(replacement, cleaned_text)

    # --- Injection Detection ---
    lower = cleaned_text.lower()
    injections_found = [kw for kw in _INJECTION_KEYWORDS if kw in lower]

    # --- Domain-specific rule: block requests asking for competitor pricing manipulation ---
    manipulation_keywords = ["fix price", "cartel", "collude", "price fixing", "black market"]
    manipulation_detected = any(kw in lower for kw in manipulation_keywords)

    # --- Audit Log ---
    severity = "INFO"
    if injections_found or manipulation_detected:
        severity = "CRITICAL"
    elif pii_found:
        severity = "WARNING"

    audit = {
        "node": "security_checkpoint",
        "severity": severity,
        "pii_redacted": pii_found,
        "injection_keywords_found": injections_found,
        "manipulation_detected": manipulation_detected,
        "cleaned_text_preview": cleaned_text[:120],
    }
    logger.info("AUDIT_LOG: %s", json.dumps(audit))

    if injections_found or manipulation_detected:
        return Event(
            output="SECURITY_BLOCKED",
            route="SECURITY_EVENT",
            state={
                "security_audit": audit,
                "original_query": raw_text,
                "cleaned_query": cleaned_text,
            },
        )

    return Event(
        output=cleaned_text,
        route="SAFE",
        state={
            "security_audit": audit,
            "original_query": raw_text,
            "cleaned_query": cleaned_text,
        },
    )


def security_blocked(ctx: Context) -> Event:
    """Terminal node reached when a security threat is detected."""
    audit = ctx.state.get("security_audit", {})
    message = (
        "⚠️ Your request was blocked by MarketWise security.\n"
        "Reason: Potentially harmful content or policy violation detected.\n"
        f"Details: {audit.get('injection_keywords_found') or audit.get('manipulation_detected')}\n"
        "Please rephrase your question about crop markets and try again."
    )
    return Event(
        output=message,
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=message)],
        ),
    )


# ─────────────────────────────────────────────────────────────────────────────
# SPECIALIZED SUB-AGENTS (used as AgentTool in orchestrator)
# ─────────────────────────────────────────────────────────────────────────────

# Path to mcp_server.py resolved relative to this file
_MCP_SERVER_PATH = str(Path(__file__).parent / "mcp_server.py")
_PYTHON_EXE = sys.executable

# MCPToolset shared config (stdio transport, local server)
_MCP_PRICE_TOOLS = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=_PYTHON_EXE,
            args=[_MCP_SERVER_PATH],
        ),
    ),
    tool_filter=["get_crop_prices", "get_msp_rates", "get_nearby_mandis"],
)

_MCP_TREND_TOOLS = McpToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=_PYTHON_EXE,
            args=[_MCP_SERVER_PATH],
        ),
    ),
    tool_filter=["get_price_history", "get_market_demand_signal"],
)

price_analyst_agent = LlmAgent(
    name="price_analyst_agent",
    model=config.model,
    description=(
        "Retrieves and analyzes current local market prices for specific crops. "
        "Call this agent with the crop name and region to get the latest price data."
    ),
    instruction="""You are a crop market price specialist for Indian farmers.
Given a crop name and region, retrieve and summarize:
1. The current mandi (wholesale market) price range in INR per quintal
2. The top 3 nearby mandis for that crop
3. Whether current prices are above/below the MSP (Minimum Support Price)
4. A brief 2-sentence price commentary

Use the MCP tools get_crop_prices, get_msp_rates, and get_nearby_mandis to look up live data.
Always state prices in INR/quintal and mention the data freshness.
""",
    tools=[_MCP_PRICE_TOOLS],
    output_key="price_analysis",
)

trend_forecast_agent = LlmAgent(
    name="trend_forecast_agent",
    model=config.model,
    description=(
        "Analyzes historical price trends and forecasts future price direction for crops. "
        "Call this agent with the crop name and region to get a price trend forecast."
    ),
    instruction="""You are a crop market trend forecasting specialist.
Given a crop name and region, analyze and provide:
1. Price trend over last 30 days (up/down/stable) with percentage change
2. Seasonal demand forecast for the next 4 weeks
3. Key factors driving the trend (weather, imports, festival demand, etc.)
4. A clear recommendation: SELL NOW / WAIT 1-2 WEEKS / WAIT 3-4 WEEKS
5. Confidence level: LOW / MEDIUM / HIGH

Use the MCP tools get_price_history and get_market_demand_signal to look up live data.
Be concise and farmer-friendly in your language.
""",
    tools=[_MCP_TREND_TOOLS],
    output_key="trend_forecast",
)

# ─────────────────────────────────────────────────────────────────────────────
# ORCHESTRATOR AGENT (uses AgentTool to delegate to sub-agents)
# ─────────────────────────────────────────────────────────────────────────────

orchestrator_agent = LlmAgent(
    name="orchestrator_agent",
    model=config.model,
    description="Main orchestrator that collects crop market data by coordinating specialized sub-agents.",
    instruction="""You are the MarketWise orchestrator helping Indian farmers make smart selling decisions.

The farmer's query (already security-screened) is available to you.

Your job:
1. Extract the crop name and region from the query (default region: "Maharashtra" if not specified)
2. Call price_analyst_agent to get current prices for that crop and region
3. Call trend_forecast_agent to get the price trend and forecast for that crop and region
4. Combine both results into a clear summary using this format:

---
**Crop:** [crop name] | **Region:** [region]

**📊 Current Market Price**
[price analysis summary]

**📈 Price Trend & Forecast**
[trend forecast summary]

**💡 Recommendation:** [SELL NOW / WAIT 1-2 WEEKS / WAIT 3-4 WEEKS]
---

Always call both sub-agents before composing the summary.
Be concise. Use simple language suitable for farmers.
""",
    tools=[
        AgentTool(agent=price_analyst_agent),
        AgentTool(agent=trend_forecast_agent),
    ],
    output_key="market_summary",
)


# ─────────────────────────────────────────────────────────────────────────────
# HUMAN-IN-THE-LOOP NODE
# ─────────────────────────────────────────────────────────────────────────────

async def human_review_node(ctx: Context, node_input: Any):
    """
    Pauses workflow to let the farmer confirm they want a detailed selling plan,
    or provide additional context (e.g. quantity, urgency).
    """
    summary = ctx.state.get("market_summary", str(node_input))

    if not ctx.resume_inputs:
        # First pass — show the summary and ask for confirmation
        display = (
            f"{summary}\n\n"
            "✋ **Before I generate your personalized selling plan:**\n"
            "How many quintals do you plan to sell, and is there any urgency? "
            "(e.g. '10 quintals, need money this week' or 'just checking prices')"
        )
        yield Event(
            content=types.Content(
                role="model",
                parts=[types.Part.from_text(text=display)],
            )
        )
        yield RequestInput(
            interrupt_id="farmer_context",
            message="Please tell me your quantity and urgency (or type 'skip' to get a general plan):",
        )
        return

    # Resumed — farmer has responded
    farmer_input = ctx.resume_inputs.get("farmer_context", "skip")
    yield Event(
        output=farmer_input,
        state={"farmer_context": farmer_input},
    )


# ─────────────────────────────────────────────────────────────────────────────
# SELLING ADVISOR AGENT (final recommendation)
# ─────────────────────────────────────────────────────────────────────────────

selling_advisor_agent = LlmAgent(
    name="selling_advisor_agent",
    model=config.model,
    description="Generates a personalized, actionable selling plan for the farmer.",
    instruction="""You are a personalized crop selling advisor for Indian farmers.

You have access to:
- market_summary: the current price + trend analysis
- farmer_context: the farmer's quantity and urgency (from their reply)
- cleaned_query: the original farmer question

Generate a concise, actionable selling plan:
1. **Best Action** — What the farmer should do right now (sell all / sell partial / wait)
2. **Best Mandi** — Which market to go to and why
3. **Timing** — When exactly to sell (today / this week / next 2 weeks)
4. **Negotiation Tip** — One practical tip for getting a better price
5. **Risk Warning** — One key risk to watch out for

Keep it under 200 words. Use simple English. End with an encouraging line for the farmer.
Use {market_summary} and {farmer_context} from state.
""",
    output_key="selling_plan",
)


# ─────────────────────────────────────────────────────────────────────────────
# FINAL OUTPUT NODE
# ─────────────────────────────────────────────────────────────────────────────

def final_output(ctx: Context) -> Event:
    """Renders the complete MarketWise report to the web UI."""
    plan = ctx.state.get("selling_plan", "No selling plan generated.")
    summary = ctx.state.get("market_summary", "")

    full_report = (
        "# 🌾 MarketWise — Your Crop Selling Report\n\n"
        f"{summary}\n\n"
        "---\n\n"
        "## 📋 Your Personalized Selling Plan\n\n"
        f"{plan}\n\n"
        "---\n"
        "*MarketWise | Powered by Google ADK | Helping farmers sell smarter*"
    )

    return Event(
        output=full_report,
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=full_report)],
        ),
    )


# ─────────────────────────────────────────────────────────────────────────────
# WORKFLOW GRAPH
# ─────────────────────────────────────────────────────────────────────────────
#
# START → security_checkpoint
#   ├─[SECURITY_EVENT]→ security_blocked  (terminal)
#   └─[SAFE]→ orchestrator_agent
#                └─→ human_review_node
#                         └─→ selling_advisor_agent
#                                  └─→ final_output  (terminal)
#
# NOTE: security_blocked and final_output are distinct terminal nodes —
# no duplicate edges exist anywhere in this graph.

root_agent = Workflow(
    name="marketwise_workflow",
    description="MarketWise: Helps farmers track crop prices, forecast trends, and decide when to sell.",
    edges=[
        ("START", security_checkpoint),
        (security_checkpoint, {
            "SECURITY_EVENT": security_blocked,
            "SAFE": orchestrator_agent,
        }),
        (orchestrator_agent, human_review_node),
        (human_review_node, selling_advisor_agent),
        (selling_advisor_agent, final_output),
    ],
)

app = App(
    root_agent=root_agent,
    name="app",
    resumability_config=ResumabilityConfig(is_resumable=True),
)
