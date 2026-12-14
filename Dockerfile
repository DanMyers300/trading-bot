FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy TZ=America/New_York
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY bot ./bot

RUN useradd --uid 1000 --create-home bot && mkdir -p /app/logs && chown bot /app/logs
USER bot

# Unhealthy if the service hasn't written a heartbeat in 5 minutes.
HEALTHCHECK --interval=1m --timeout=10s --start-period=2m \
  CMD /app/.venv/bin/python -c "import datetime as d,pathlib,sys; t=d.datetime.fromisoformat(pathlib.Path('/app/logs/heartbeat').read_text()); sys.exit((d.datetime.now(t.tzinfo)-t).total_seconds()>300)"

CMD ["/app/.venv/bin/python", "-m", "bot.service", "run"]
