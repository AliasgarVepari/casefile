.DEFAULT_GOAL := help
.PHONY: help install dev dev-backend dev-frontend run build test test-backend test-frontend lint fmt eval record fastforward clean

BACKEND_PORT ?= 8000

help:
	@echo "make dev    start backend (:$(BACKEND_PORT)) and frontend (:5173) with reload; open http://localhost:5173"
	@echo "make run    build the frontend and serve everything from the backend on :$(BACKEND_PORT), as in production"
	@echo "make test   lint, type-check and run all tests (no network, no API key)"
	@echo "make eval   offline scorecard from a fixed seed (AGENT=live to use the real model)"
	@echo "make fastforward  a simulated week reviewed by the simulated reviewer, written to the memory seed"
	@echo "make record record scenarios and investigations for replay mode (real model, costs money)"
	@echo "make fmt    format and auto-fix Python"

# Dependencies reinstall only when a manifest or lockfile changes.
backend/.venv: backend/pyproject.toml backend/uv.lock
	cd backend && uv sync
	@touch $@

frontend/node_modules: frontend/package.json frontend/package-lock.json
	cd frontend && npm install --no-audit --no-fund
	@touch $@

install: backend/.venv frontend/node_modules

dev: install
	@$(MAKE) -j2 dev-backend dev-frontend

dev-backend:
	cd backend && uv run uvicorn app.main:app --reload --port $(BACKEND_PORT)

dev-frontend:
	cd frontend && npm run dev

build: frontend/node_modules
	cd frontend && npm run build

run: backend/.venv build
	cd backend && uv run uvicorn app.main:app --port $(BACKEND_PORT)

test: lint test-backend test-frontend

lint: backend/.venv
	cd backend && uv run ruff check . && uv run ruff format --check .

test-backend: backend/.venv
	cd backend && uv run pytest -q

test-frontend: frontend/node_modules
	cd frontend && npm run typecheck && npm test

fmt: backend/.venv
	cd backend && uv run ruff check --fix . && uv run ruff format .

# AGENT=baseline (default): no model, free and repeatable. AGENT=live: the real model, which
# spends free-tier requests (about four per case, some 300 for the full run).
AGENT ?= baseline
# Weeks of scenarios in minutes, reviewed by the simulated reviewer, written to the memory seed
# (docs/design.md, section 4). Free with the no-model baseline; AGENT=live uses the site's
# Gemini model and costs money (ask the owner first), stopping at MAX_USD.
fastforward: backend/.venv
	cd backend && uv run python -m app.scoring.fastforward --days $(or $(DAYS),7) --agent $(or $(AGENT),baseline) $(if $(MAX_USD),--max-usd $(MAX_USD),)

eval: backend/.venv
	cd backend && uv run python -m app.scoring.evaluate --agent $(AGENT)

# Records every scenario (or only CODES="F1 D4") with the real model, for replay mode. Stops
# asking the model once $1.85 is spent (MAX_USD=... to change it).
record: backend/.venv
	cd backend && uv run python -m app.scoring.record $(CODES) $(if $(MAX_USD),--max-usd $(MAX_USD),)

clean:
	rm -rf backend/.venv backend/.pytest_cache backend/.ruff_cache frontend/node_modules frontend/dist
