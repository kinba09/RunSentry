FROM node:24.17.0-bookworm-slim@sha256:862263c612aa437e3037674b85419622a9d93bff80aa1eee5398dfe686375532 AS node-runtime

FROM mcr.microsoft.com/playwright:v1.55.0-noble@sha256:b27e719ecbfef153e13fd24e8341736733bf2658b229677eb21ff57ff5d7fb29

ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
COPY --from=node-runtime /usr/local/ /usr/local/
RUN corepack enable pnpm && useradd --create-home --uid 10001 runsentry
WORKDIR /workspace
RUN chown runsentry:runsentry /workspace
USER runsentry
COPY --chown=runsentry:runsentry package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY --chown=runsentry:runsentry apps/web/package.json apps/web/package.json
RUN pnpm install --frozen-lockfile
COPY --chown=runsentry:runsentry apps/web apps/web
CMD ["pnpm", "--filter", "@runsentry/web", "exec", "playwright", "test"]
