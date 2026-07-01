# MarketWise — Makefile
# Run from inside the marketwise/ directory.

AGENT_DIR := app

.PHONY: install playground run test lint

install:
	uv sync

playground:
	@echo "Starting MarketWise playground at http://localhost:18081 ..."
	@echo "On Windows use: uv run adk web $(AGENT_DIR) --host 127.0.0.1 --port 18081 --reload_agents"
	uv run adk web $(AGENT_DIR) --host 127.0.0.1 --port 18081 --reload_agents

run:
	uv run uvicorn $(AGENT_DIR).fast_api_app:app --host 0.0.0.0 --port 8080 --reload

test:
	uv run pytest tests/ -v

lint:
	uv run ruff check $(AGENT_DIR)/
