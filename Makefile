.DEFAULT_GOAL := help
.PHONY: help install dev dev-backend dev-frontend run build test test-backend test-frontend lint fmt eval clean

BACKEND_PORT ?= 8000

help:
	@echo "make dev    start backend (:$(BACKEND_PORT)) and frontend (:5173) with reload; open http://localhost:5173"
	@echo "make run    build the frontend and serve everything from the backend on :$(BACKEND_PORT), as in production"
	@echo "make test   lint, type-check and run all tests (no network, no API key)"
	@echo "make eval   offline evaluation scorecard (not implemented until milestone M7)"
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

eval:
	@echo "make eval is not implemented yet. It arrives with milestone M7 (review and scorecard)." && exit 1

clean:
	rm -rf backend/.venv backend/.pytest_cache backend/.ruff_cache frontend/node_modules frontend/dist
