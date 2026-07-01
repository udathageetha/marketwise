# ruff: noqa
"""
MarketWise MCP Server — stdio transport
Exposes 5 domain-specific tools for crop market data:
  1. get_crop_prices        — current mandi prices for a crop + region
  2. get_price_history      — 30-day historical price data
  3. get_msp_rates          — Government Minimum Support Price for a crop
  4. get_nearby_mandis      — list of mandis near a location
  5. get_market_demand_signal — demand/supply signal for a crop this week
"""

import asyncio
import json
import random
from datetime import datetime, timedelta

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

# ─────────────────────────────────────────────────────────────────────────────
# Simulated market database (realistic Indian crop market data)
# In production these would call real APIs like Agmarknet, eNAM, IMD, etc.
# ─────────────────────────────────────────────────────────────────────────────

_CROP_BASE_PRICES = {
    "wheat":        {"min": 2100, "max": 2350, "msp": 2275, "unit": "INR/quintal"},
    "rice":         {"min": 2000, "max": 2400, "msp": 2300, "unit": "INR/quintal"},
    "onion":        {"min": 800,  "max": 2500, "msp": None,  "unit": "INR/quintal"},
    "tomato":       {"min": 400,  "max": 3000, "msp": None,  "unit": "INR/quintal"},
    "potato":       {"min": 600,  "max": 1800, "msp": None,  "unit": "INR/quintal"},
    "soybean":      {"min": 4000, "max": 4800, "msp": 4892, "unit": "INR/quintal"},
    "cotton":       {"min": 6500, "max": 7500, "msp": 7121, "unit": "INR/quintal"},
    "sugarcane":    {"min": 315,  "max": 340,  "msp": 340,  "unit": "INR/quintal"},
    "maize":        {"min": 1750, "max": 2100, "msp": 2090, "unit": "INR/quintal"},
    "turmeric":     {"min": 7000, "max": 14000,"msp": None,  "unit": "INR/quintal"},
    "chilli":       {"min": 5000, "max": 18000,"msp": None,  "unit": "INR/quintal"},
    "groundnut":    {"min": 5200, "max": 6300, "msp": 6783, "unit": "INR/quintal"},
}

_MANDIS_BY_STATE = {
    "maharashtra": ["Pune APMC", "Nashik APMC", "Aurangabad Mandi", "Kolhapur APMC", "Nagpur APMC"],
    "punjab":      ["Amritsar Mandi", "Ludhiana APMC", "Bathinda Mandi", "Patiala APMC", "Jalandhar Mandi"],
    "uttar pradesh": ["Agra Mandi", "Kanpur APMC", "Varanasi Mandi", "Lucknow APMC", "Bareilly Mandi"],
    "rajasthan":   ["Jaipur Mandi", "Jodhpur APMC", "Kota Mandi", "Ajmer APMC", "Bikaner Mandi"],
    "karnataka":   ["Hubli Mandi", "Shimoga APMC", "Gulbarga Mandi", "Mysore APMC", "Belgaum Mandi"],
    "madhya pradesh": ["Indore Mandi", "Bhopal APMC", "Ujjain Mandi", "Gwalior APMC", "Jabalpur Mandi"],
}

_DEFAULT_MANDIS = ["Local APMC", "District Mandi", "State APMC", "Block Mandi", "Central Mandi"]


def _get_crop_data(crop: str) -> dict:
    return _CROP_BASE_PRICES.get(crop.lower(), {
        "min": 1500, "max": 3000, "msp": None, "unit": "INR/quintal"
    })


def _current_price(crop_data: dict) -> int:
    """Simulate a realistic current price within range."""
    base = random.randint(crop_data["min"], crop_data["max"])
    return round(base / 10) * 10  # round to nearest 10


# ─────────────────────────────────────────────────────────────────────────────
# MCP Server Setup
# ─────────────────────────────────────────────────────────────────────────────

server = Server("marketwise-mcp")


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="get_crop_prices",
            description=(
                "Get current mandi (wholesale market) prices for a specific crop in a region. "
                "Returns price range, top 3 mandis, and MSP comparison."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "crop": {"type": "string", "description": "Crop name (e.g. wheat, onion, tomato)"},
                    "region": {"type": "string", "description": "State or district name in India"},
                },
                "required": ["crop", "region"],
            },
        ),
        Tool(
            name="get_price_history",
            description=(
                "Get historical price data for a crop over the last 30 days in a region. "
                "Returns a list of daily prices and the overall trend."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "crop": {"type": "string", "description": "Crop name"},
                    "region": {"type": "string", "description": "State or district name"},
                    "days": {"type": "integer", "description": "Number of past days (default: 30, max: 90)"},
                },
                "required": ["crop", "region"],
            },
        ),
        Tool(
            name="get_msp_rates",
            description=(
                "Get the Government of India Minimum Support Price (MSP) for a crop for the current season. "
                "Returns MSP in INR/quintal and whether current market price is above or below MSP."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "crop": {"type": "string", "description": "Crop name"},
                },
                "required": ["crop"],
            },
        ),
        Tool(
            name="get_nearby_mandis",
            description=(
                "Get a list of the top 5 nearby agricultural markets (mandis/APMCs) for a given location. "
                "Returns mandi names, distance estimates, and their specialty crops."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "City, district, or state name"},
                    "crop": {"type": "string", "description": "Crop to filter mandis that trade this crop (optional)"},
                },
                "required": ["location"],
            },
        ),
        Tool(
            name="get_market_demand_signal",
            description=(
                "Get the current demand and supply signal for a crop in a region this week. "
                "Returns demand level (HIGH/MEDIUM/LOW), supply level, and a price pressure indicator."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "crop": {"type": "string", "description": "Crop name"},
                    "region": {"type": "string", "description": "State or region"},
                },
                "required": ["crop", "region"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:

    # ── Tool 1: get_crop_prices ─────────────────────────────────────────────
    if name == "get_crop_prices":
        crop = arguments.get("crop", "wheat").lower()
        region = arguments.get("region", "Maharashtra")
        data = _get_crop_data(crop)
        current = _current_price(data)
        msp = data.get("msp")
        msp_status = "N/A (No MSP for this crop)"
        if msp:
            diff = current - msp
            pct = round((diff / msp) * 100, 1)
            msp_status = f"₹{msp} | Current is {'above' if diff >= 0 else 'below'} MSP by ₹{abs(diff)} ({abs(pct)}%)"

        state_key = region.lower()
        mandis = _MANDIS_BY_STATE.get(state_key, _DEFAULT_MANDIS)[:3]

        result = {
            "crop": crop,
            "region": region,
            "current_price": f"₹{current}/{data['unit'].split('/')[1]}",
            "price_range_today": f"₹{data['min']} – ₹{data['max']} per quintal",
            "top_3_mandis": mandis,
            "msp_comparison": msp_status,
            "data_freshness": f"As of {datetime.now().strftime('%d-%b-%Y %H:%M')} IST",
        }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    # ── Tool 2: get_price_history ───────────────────────────────────────────
    elif name == "get_price_history":
        crop = arguments.get("crop", "wheat").lower()
        region = arguments.get("region", "Maharashtra")
        days = min(int(arguments.get("days", 30)), 90)
        data = _get_crop_data(crop)

        history = []
        price = _current_price(data)
        for i in range(days, 0, -1):
            date = (datetime.now() - timedelta(days=i)).strftime("%d-%b")
            price = max(data["min"], min(data["max"], price + random.randint(-80, 80)))
            history.append({"date": date, "price": f"₹{round(price/10)*10}"})

        first_price = int(history[0]["price"].replace("₹", ""))
        last_price = int(history[-1]["price"].replace("₹", ""))
        change_pct = round(((last_price - first_price) / first_price) * 100, 1)
        trend = "RISING 📈" if change_pct > 2 else "FALLING 📉" if change_pct < -2 else "STABLE ➡️"

        result = {
            "crop": crop,
            "region": region,
            "period": f"Last {days} days",
            "trend": trend,
            "change_percent": f"{change_pct:+.1f}%",
            "price_history": history[-10:],  # return last 10 for brevity
            "data_freshness": datetime.now().strftime("%d-%b-%Y"),
        }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    # ── Tool 3: get_msp_rates ───────────────────────────────────────────────
    elif name == "get_msp_rates":
        crop = arguments.get("crop", "wheat").lower()
        data = _get_crop_data(crop)
        msp = data.get("msp")
        current = _current_price(data)

        if msp:
            diff = current - msp
            verdict = "✅ Market is paying ABOVE MSP" if diff >= 0 else "⚠️ Market is paying BELOW MSP"
            result = {
                "crop": crop,
                "msp_2024_25": f"₹{msp} per quintal",
                "current_market_price": f"₹{current} per quintal",
                "difference": f"₹{diff:+d}",
                "verdict": verdict,
                "source": "CACP (Commission for Agricultural Costs and Prices)",
                "season": "Kharif/Rabi 2024-25",
            }
        else:
            result = {
                "crop": crop,
                "msp_2024_25": "Not applicable (this crop does not have a government MSP)",
                "current_market_price": f"₹{current} per quintal",
                "note": "Price is determined purely by market demand and supply",
            }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    # ── Tool 4: get_nearby_mandis ───────────────────────────────────────────
    elif name == "get_nearby_mandis":
        location = arguments.get("location", "Maharashtra")
        crop = arguments.get("crop", "").lower()
        state_key = location.lower()
        mandis = _MANDIS_BY_STATE.get(state_key, _DEFAULT_MANDIS)

        mandi_list = []
        for i, m in enumerate(mandis[:5]):
            dist = random.choice([8, 12, 18, 25, 34, 42, 55])
            mandi_list.append({
                "name": m,
                "distance_km": dist,
                "rating": round(random.uniform(3.5, 4.8), 1),
                "active_days": "Mon-Sat",
                "specialty_crops": [crop] if crop else ["wheat", "vegetables", "pulses"],
                "contact": f"+91-{random.randint(7000000000, 9999999999)}",
            })

        result = {
            "location": location,
            "crop_filter": crop or "all crops",
            "nearby_mandis": sorted(mandi_list, key=lambda x: x["distance_km"]),
            "tip": "Visit early morning (6–9 AM) for best prices and freshest buyers.",
        }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    # ── Tool 5: get_market_demand_signal ───────────────────────────────────
    elif name == "get_market_demand_signal":
        crop = arguments.get("crop", "wheat").lower()
        region = arguments.get("region", "Maharashtra")
        data = _get_crop_data(crop)

        demand_levels = ["HIGH", "MEDIUM", "LOW"]
        demand = random.choice(demand_levels)
        supply = random.choice(demand_levels)

        # Price pressure: HIGH demand + LOW supply = bullish; opposite = bearish
        if demand == "HIGH" and supply == "LOW":
            pressure = "BULLISH 🟢 — Prices likely to rise"
        elif demand == "LOW" and supply == "HIGH":
            pressure = "BEARISH 🔴 — Prices likely to fall"
        else:
            pressure = "NEUTRAL 🟡 — Prices likely to stay stable"

        factors = []
        if demand == "HIGH":
            factors.append("Festival/wedding season boosting demand")
        if supply == "LOW":
            factors.append("Delayed arrivals due to rain in growing regions")
        if not factors:
            factors.append("Normal seasonal supply-demand equilibrium")

        result = {
            "crop": crop,
            "region": region,
            "week_of": datetime.now().strftime("Week of %d-%b-%Y"),
            "demand_level": demand,
            "supply_level": supply,
            "price_pressure": pressure,
            "key_factors": factors,
            "recommendation": (
                "Good time to sell" if demand == "HIGH" else
                "Consider holding if you can store" if supply == "HIGH" else
                "Monitor daily before deciding"
            ),
        }
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    else:
        return [TextContent(type="text", text=json.dumps({"error": f"Unknown tool: {name}"}))]


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

async def main():
    async with stdio_server() as streams:
        await server.run(
            streams[0],
            streams[1],
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())
