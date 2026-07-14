FROM python:3.13.14-slim-bookworm@sha256:de89ed8283721548f7f9c8acfd19d638f435fa3870693a017890e94be5d37fc6

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/workspace/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.9.26@sha256:9a23023be68b2ed09750ae636228e903a54a05ea56ed03a934d00fe9fbeded4b /uv /uvx /bin/
WORKDIR /workspace

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY apps/api apps/api
COPY apps/cli apps/cli
COPY packages packages
COPY services services
COPY deploy deploy
COPY examples examples
COPY scripts scripts
COPY tests/golden-traces tests/golden-traces
RUN uv sync --frozen --all-packages --no-dev

RUN useradd --create-home --uid 10001 runsentry && chown -R runsentry:runsentry /workspace
USER runsentry

CMD ["runsentry-api"]
