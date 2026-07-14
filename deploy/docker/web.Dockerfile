FROM node:24.17.0-bookworm-slim@sha256:862263c612aa437e3037674b85419622a9d93bff80aa1eee5398dfe686375532 AS builder
WORKDIR /workspace
RUN corepack enable
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json apps/web/package.json
RUN pnpm install --frozen-lockfile
COPY apps/web apps/web
ARG NEXT_PUBLIC_RUNSENTRY_API_URL
ARG RUNSENTRY_INTERNAL_API_URL=http://api:8000
ENV NEXT_PUBLIC_RUNSENTRY_API_URL=$NEXT_PUBLIC_RUNSENTRY_API_URL
ENV RUNSENTRY_INTERNAL_API_URL=$RUNSENTRY_INTERNAL_API_URL
RUN pnpm --filter @runsentry/web build

FROM node:24.17.0-bookworm-slim@sha256:862263c612aa437e3037674b85419622a9d93bff80aa1eee5398dfe686375532 AS runner
ENV NODE_ENV=production HOSTNAME=0.0.0.0 PORT=3000 RUNSENTRY_INTERNAL_API_URL=http://api:8000
WORKDIR /app
RUN useradd --create-home --uid 10001 runsentry
COPY --from=builder --chown=runsentry:runsentry /workspace/apps/web/.next/standalone ./
COPY --from=builder --chown=runsentry:runsentry /workspace/apps/web/.next/static ./apps/web/.next/static
USER runsentry
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
