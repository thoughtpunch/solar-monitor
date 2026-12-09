# syntax=docker/dockerfile:1.7

FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

COPY pyproject.toml README.md LICENSE robots.txt ./
COPY src ./src
COPY web ./web

RUN python -m pip install --upgrade pip \
    && python -m pip wheel --wheel-dir /wheels .


FROM python:3.12-slim AS runtime

LABEL org.opencontainers.image.title="Solar Monitor" \
      org.opencontainers.image.description="Universal AI-ready home solar & battery monitoring platform and MCP server" \
      org.opencontainers.image.url="https://github.com/thoughtpunch/solar-monitor" \
      org.opencontainers.image.source="https://github.com/thoughtpunch/solar-monitor" \
      org.opencontainers.image.licenses="MIT" \
      io.modelcontextprotocol.server.name="io.github.thoughtpunch/solar-monitor"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SOLAR_DATA_DIR=/data \
    WEB_HOST=0.0.0.0 \
    WEB_PORT=8077

RUN groupadd --gid 1000 solar \
    && useradd --uid 1000 --gid solar --create-home --shell /bin/sh solar \
    && mkdir -p /data \
    && chown -R solar:solar /data

COPY --from=builder /wheels /wheels
RUN python -m pip install --no-index --find-links=/wheels solar-monitor \
    && rm -rf /wheels

USER solar
WORKDIR /data
VOLUME ["/data"]

EXPOSE 8077 8078

HEALTHCHECK --interval=60s --timeout=5s --start-period=10s --retries=3 \
    CMD ["solar-monitor", "--version"]

ENTRYPOINT ["solar-monitor"]
CMD ["web", "--host", "0.0.0.0", "--port", "8077"]
