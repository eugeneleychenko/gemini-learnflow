# ── LearnFlow Dockerfile ───────────────────────────────────
# Multi-stage build: slim Python 3.12 image for Cloud Run.
# Build context: repo root.
#
# Adapted from Mythweaver — same base, learnflow-specific paths.

# ── Stage 1: Build deps ────────────────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip \
    && pip install --no-cache-dir --prefix=/install -r requirements.txt


# ── Stage 2: Runtime image ─────────────────────────────────
FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="LearnFlow"
LABEL org.opencontainers.image.description="Visual Educational Explainer powered by Gemini"

# Non-root user for Cloud Run security
RUN useradd -m -u 1000 learnflow

WORKDIR /app

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Copy application source
COPY src/ ./src/
COPY frontend/ ./frontend/

# Image storage directory
RUN mkdir -p /tmp/learnflow-images && \
    chown -R learnflow:learnflow /tmp/learnflow-images /app

USER learnflow

# Cloud Run injects PORT env var (default 8080)
ENV PORT=8080 \
    IMAGE_DIR=/tmp/learnflow-images \
    IMAGE_BASE_URL=/images \
    PYTHONUNBUFFERED=1

EXPOSE $PORT

CMD ["sh", "-c", \
     "uvicorn src.server:app --host 0.0.0.0 --port ${PORT} --workers 1 --log-level info"]
