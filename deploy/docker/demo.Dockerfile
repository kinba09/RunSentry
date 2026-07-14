FROM python:3.13.14-slim-bookworm@sha256:de89ed8283721548f7f9c8acfd19d638f435fa3870693a017890e94be5d37fc6

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
COPY --from=ghcr.io/astral-sh/uv:0.9.26@sha256:9a23023be68b2ed09750ae636228e903a54a05ea56ed03a934d00fe9fbeded4b /uv /uvx /bin/
WORKDIR /app
COPY examples/custom-python-agent ./
RUN uv sync --no-dev
RUN useradd --create-home --uid 10001 demo && chown -R demo:demo /app
USER demo
CMD ["runsentry-demo-agent"]
