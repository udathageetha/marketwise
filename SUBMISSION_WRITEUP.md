# MarketWise — Submission Write-Up

## Problem Statement

India has over 100 million smallholder farmers who face a critical information asymmetry: large traders and aggregators have access to real-time price feeds, historical data, and market intelligence, while farmers must rely on word-of-mouth and middlemen to decide when and where to sell their produce. This information gap costs Indian farmers an estimated ₹1 lakh crore annually in sub-optimal selling decisions. A farmer who sells wheat in the wrong mandi at the wrong time can receive 20–30% less than the optimal price.

**MarketWise** directly addresses this gap by giving every farmer with a smartphone access to the same market intelligence that was previously only available to large agribusinesses.

---

## Solution Architecture

MarketWise is a multi-agent AI system built on **Google ADK 2.0** using the Workflow graph API. It orchestrates specialized agents, a local MCP server, a security checkpoint, and a human-in-the-loop (HITL) pause to produce personalized, actionable selling recommendations.

```
User Input
    │
    ▼
┌─────────────────────────────────────────────────────────────────┐
│                    MarketWise Workflow                           │
│                                                                  │
│  START ──► [Security Checkpoint]                                 │
│                  │                                               │
│           ┌──────┴──────────┐                                    │
│       SECURITY_EVENT      SAFE                                   │
│           │                  │                                   │
│           ▼                  ▼                                   │
│    [Blocked ⛔]     [Orchestrator Agent] ◄── AgentTool ──┐      │
│                           │                               │      │
│                    ┌──────┴──────────┐                   │      │
│                    ▼                  ▼                   │      │
│           [Price Analyst]   [Trend Forecaster]           │      │
│           (MCP Tools x3)    (MCP Tools x2)               │      │
│                    └──────┬──────────┘                   │      │
│                           ▼                               │      │
│                   [Human Review ✋]                        │      │
│                           ▼                               │      │
│                  [Selling Advisor]                         │      │
│                           ▼                               │      │
│                  [Final Output 📋]                         │      │
│                                                           │      │
│  ┌─────────────────────────────────────┐                  │      │
│  │  MCP Server (stdio)                 │──────────────────┘      │
│  │  • get_crop_prices                  │                         │
│  │  • get_price_history                │                         │
│  │  • get_msp_rates                    │                         │
│  │  • get_nearby_mandis                │                         │
│  │  • get_market_demand_signal         │                         │
│  └─────────────────────────────────────┘                         │
└─────────────────────────────────────────────────────────────────┘
```

---

## Concepts Used

### ✅ ADK Multi-Agent (Workflow Graph)

- **File:** `app/agent.py`
- Uses `google.adk.workflow.Workflow` — the ADK 2.0 graph-based agent engine
- 6 nodes connected by directed edges with named routes (`SAFE`, `SECURITY_EVENT`)
- **1 orchestrator** (`orchestrator_agent`) + **2 specialized LlmAgents** (`price_analyst_agent`, `trend_forecast_agent`) + **3 function nodes** (`security_checkpoint`, `human_review_node`, `final_output`)
- `ctx.state` used via `Event(state={...})` for passing data between nodes (price analysis, trend forecast, farmer context, audit log)
- `AgentTool` used in `orchestrator_agent` to delegate to `price_analyst_agent` and `trend_forecast_agent`

### ✅ MCP Server

- **File:** `app/mcp_server.py`
- Built with the **MCP Python SDK** using **stdio transport**
- 5 domain-specific tools exposed:
  | Tool | Purpose |
  |------|---------|
  | `get_crop_prices` | Current mandi price range + top 3 markets |
  | `get_price_history` | 30-day historical prices + trend % |
  | `get_msp_rates` | Government MSP comparison |
  | `get_nearby_mandis` | Closest APMCs with ratings + contact |
  | `get_market_demand_signal` | Weekly demand/supply pressure indicator |
- Wired into 2 agents via `McpToolset` with `StdioConnectionParams`
  - `price_analyst_agent` → tools: `get_crop_prices`, `get_msp_rates`, `get_nearby_mandis`
  - `trend_forecast_agent` → tools: `get_price_history`, `get_market_demand_signal`

### ✅ Security Checkpoint

- **File:** `app/agent.py` — `security_checkpoint()` function node
- **PII Scrubbing:** Regex patterns for phone numbers, email addresses, credit card numbers, Aadhaar, and PAN card numbers
- **Prompt Injection Detection:** Keyword scanning for 10 known injection phrases (`ignore previous instructions`, `act as`, `jailbreak`, etc.)
- **Domain Rule:** Detects price-fixing / cartel language (`fix price`, `collude`, `cartel`, `black market`) as a manipulation attempt
- **Audit Log:** Every invocation emits a structured JSON log with `severity` (INFO / WARNING / CRITICAL), PII fields found, injection keywords matched
- Routes to `SECURITY_EVENT` branch on threat; `SAFE` branch for clean input

### ✅ Agents CLI

- Project scaffolded with: `agents-cli scaffold create marketwise --deployment-target agent_runtime --agent adk`
- `GEMINI.md` auto-generated by agents-cli with project coding conventions
- `agents-cli-manifest.yaml` present for deployment lifecycle management
- Playground launched via: `uv run adk web app --host 127.0.0.1 --port 18081 --reload_agents`
- `Makefile` targets: `install`, `playground`, `run`, `test`, `lint`

---

## Security Design

| Control | Implementation | Why It Matters for Agriculture |
|---------|---------------|-------------------------------|
| PII Scrubbing | Regex on Aadhaar, PAN, phone, email, card numbers | Farmers may share personal documents when asking for subsidy info; must not be logged or leaked |
| Injection Detection | 10-keyword blocklist | Prevents attackers from hijacking the agent to spread false price information |
| Manipulation Detection | Anti-cartel keyword list | Prevents the platform from being used for illegal price-fixing among traders |
| Structured Audit Log | JSON log on every security decision with severity | Provides traceability for compliance and debugging |
| Routing | `SECURITY_EVENT` edge → terminal blocked node | Ensures no market data is returned when a threat is detected |

---

## MCP Server Design

| Tool | Data Source | Purpose |
|------|------------|---------|
| `get_crop_prices` | Simulated (Agmarknet-style) | Gives farmer the current mandi price range and top nearby markets |
| `get_price_history` | Simulated 30-day series | Shows whether prices are trending up or down over the past month |
| `get_msp_rates` | CACP 2024-25 MSP data | Tells farmer if the market is paying above or below the government minimum |
| `get_nearby_mandis` | State-keyed mandi directory | Helps farmer choose the most accessible and specialized market |
| `get_market_demand_signal` | Simulated demand/supply model | Weekly HIGH/MEDIUM/LOW signal with price pressure indicator |

> **Production path:** These tools are designed to be dropped-in replaced with real API calls to Agmarknet (data.gov.in), eNAM (enam.gov.in), and IMD weather APIs without changing the agent code.

---

## HITL Flow

The `human_review_node` pauses the workflow after the market analysis is complete, using `RequestInput` from the ADK Events API. The workflow:

1. Displays the price + trend summary to the farmer
2. Asks: *"How many quintals do you plan to sell, and is there any urgency?"*
3. The farmer responds (e.g., "10 quintals, need money this week")
4. The workflow resumes with `ctx.resume_inputs["farmer_context"]`
5. `selling_advisor_agent` uses that context to generate a personalised plan

**Why HITL here?** A generic recommendation ignores individual circumstances. A farmer with 50 quintals and a loan due tomorrow has different needs than one with 5 quintals and no urgency. HITL ensures the final recommendation is personalised, not generic.

---

## Demo Walkthrough

Refer to the 3 sample test cases in [README.md](README.md):

1. **Test Case 1** — Onion price check in Maharashtra with 20 quintals: exercises the full happy path including HITL
2. **Test Case 2** — Injection attempt with price-fixing language: demonstrates security block
3. **Test Case 3** — Wheat MSP comparison in Punjab: demonstrates MSP-aware price analysis and trend forecast

---

## Impact & Value Statement

**Who benefits:**
- **115 million smallholder farmers** in India who lack access to real-time market data
- **Rural women farmers** who face additional barriers reaching distant mandis
- **FPOs (Farmer Producer Organisations)** that aggregate and sell on behalf of small farmers

**How it helps:**
- Eliminates the information gap between farmers and large traders
- Reduces post-harvest losses by optimising sell timing (estimated 10–15% price improvement)
- Protects farmers from middlemen who quote false prices
- Scales to any crop, any state — one agent, all Indian commodity markets

**Why ADK?** The multi-agent + MCP + security + HITL architecture means MarketWise is not just a chatbot — it is a structured, auditable decision pipeline that can be trusted with financial advice for millions of vulnerable users.

---

*MarketWise | Agents for Good — Agriculture Track | Built with Google ADK 2.0*
