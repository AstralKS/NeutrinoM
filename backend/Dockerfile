# ==============================================================================
# Multi-stage Dockerfile for Neutrino Backend API
# Optimized for AWS EC2 Free Tier (1GB RAM t2.micro / t3.micro)
# ==============================================================================

# ── Stage 1: Build & Dependencies ──
FROM python:3.12-slim AS builder

WORKDIR /app

# Install minimal build tools for wheels compilation
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Create virtual environment to isolate dependencies
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy dependency files first to maximize Docker layer cache reuse
COPY requirements.txt pyproject.toml ./

# Install python dependencies into virtualenv without caching wheels to save disk space
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt


# ── Stage 2: Minimal Production Runtime ──
FROM python:3.12-slim AS runner

WORKDIR /app

# Create dedicated non-root user and group
RUN groupadd -g 10001 neutrino && \
    useradd -u 10001 -g neutrino -s /bin/bash -m neutrino

# Copy virtual environment from builder stage
COPY --from=builder /opt/venv /opt/venv

# Configure runtime environment variables
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    PORT=8000

# Copy application source code and migrations
COPY --chown=neutrino:neutrino pyproject.toml README.md ./
COPY --chown=neutrino:neutrino src/ ./src/
COPY --chown=neutrino:neutrino migrations/ ./migrations/

# Install the advisor package into venv without pulling extra dependencies
RUN pip install --no-cache-dir --no-deps -e . && \
    chown -R neutrino:neutrino /app /opt/venv

# Switch to non-root user
USER neutrino

# Expose API port
EXPOSE 8000

# In-container Python health check (avoids installing curl/wget in image)
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

# Start Uvicorn with a single worker (essential for 1GB RAM constraint)
CMD ["uvicorn", "advisor.api.endpoints:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
