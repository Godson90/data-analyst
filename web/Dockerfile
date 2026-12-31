# syntax=docker/dockerfile:1.7
# Next.js standalone server, UID 10001. Build from the web/ directory:
#   docker build --build-arg GIT_SHA=$(git rev-parse HEAD) -t local/web web

# Pinned by digest. Digest resolved from the tag node:24-slim on 2026-12-30
# (docker buildx imagetools inspect node:24-slim). Bump both together.
FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS build
WORKDIR /build
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# No secrets at build time: Auth/Entra settings (AUTH_*, API URL, APP_ENV) are runtime env on
# the Container App. Pages are request-time only, so the build reads none of them.
RUN npm run build

FROM node:24-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS runtime
ARG GIT_SHA=unknown
ENV NODE_ENV=production \
    PORT=3000 \
    HOSTNAME=0.0.0.0 \
    NEXT_TELEMETRY_DISABLED=1 \
    APP_GIT_SHA=$GIT_SHA
WORKDIR /app
COPY --from=build /build/.next/standalone ./
COPY --from=build /build/.next/static ./.next/static
COPY --from=build /build/public ./public
# Build output can be group/world-writable; the service user must be able to write nothing.
RUN chmod -R go-w /app
LABEL org.opencontainers.image.source="https://github.com/Godson90/data-analyst"
USER 10001
EXPOSE 3000
CMD ["node", "server.js"]
