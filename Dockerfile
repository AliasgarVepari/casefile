# syntax=docker/dockerfile:1

# Stage 1: build the frontend to static files.
FROM node:26-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Stage 2: the backend, which also serves the built frontend.
FROM python:3.12-slim AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.11.16 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PORT=8000

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev

COPY backend/app ./app
# app.config resolves the frontend at <repo root>/frontend/dist, which is /app/frontend/dist here.
COPY --from=frontend /build/dist /app/frontend/dist

# The world's SQLite file lives in /data. It is rebuilt on every start, so no volume is needed.
RUN useradd --create-home --uid 10001 casefile && mkdir /data && chown casefile /data
ENV DATABASE_PATH=/data/casefile.db
USER casefile

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD ["/app/backend/.venv/bin/python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ['PORT']}/api/health\", timeout=2)"]

CMD ["sh", "-c", "exec /app/backend/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
