# Production Circuiter Studio + Hosted MCP Server image (Python + KiCad 8 + Java for optional Freerouting)
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CIRCUITER_HOST=0.0.0.0 \
    CIRCUITER_PORT=8000 \
    CIRCUITER_WORKSPACE=/data/workspace \
    CIRCUITER_REQUIRE_AUTH=1

# Install Python 3, KiCad 8 CLI (via official KiCad 8 PPA), and headless JRE (for Freerouting)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    software-properties-common \
    python3 \
    python3-pip \
    python3-venv \
    openjdk-21-jre-headless \
    && add-apt-repository --yes ppa:kicad/kicad-8.0-releases \
    && apt-get update \
    && apt-get install -y --no-install-recommends kicad \
    && rm -rf /var/lib/apt/lists/*

# Create non-root runtime user and persistent data directory
RUN useradd --create-home --shell /bin/bash circuiter \
    && mkdir -p /app /data/workspace \
    && chown -R circuiter:circuiter /app /data

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts

RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install . "psycopg[binary]>=3.1,<4.0" \
    && chown -R circuiter:circuiter /opt/venv /app

ENV PATH="/opt/venv/bin:${PATH}"

USER circuiter

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD sh -c 'curl -fsS "http://127.0.0.1:${PORT:-${CIRCUITER_PORT}}/api/health" || exit 1'

CMD ["sh", "-c", "exec circuiter serve --host \"${CIRCUITER_HOST}\" --port \"${PORT:-${CIRCUITER_PORT}}\" --workspace \"${CIRCUITER_WORKSPACE}\""]
