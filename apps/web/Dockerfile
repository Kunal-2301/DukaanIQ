# syntax=docker/dockerfile:1.7
# DukaanIQ web app (owner dashboard, POS, platform admin) as a Next.js standalone server.
# The browser calls the API on the same origin (/api/v1). In the cloud, Caddy sends /api to the API container before
# requests reach this server; on a shop's local server this server forwards /api itself, to API_INTERNAL_URL, which
# Next freezes at build time.
ARG NODE_VERSION=24

FROM node:${NODE_VERSION}-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --no-audit --no-fund

FROM node:${NODE_VERSION}-alpine AS build
WORKDIR /app
ARG API_INTERNAL_URL=http://api:8000
ENV API_INTERNAL_URL=${API_INTERNAL_URL} NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM node:${NODE_VERSION}-alpine AS runtime
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
RUN addgroup -S -g 10001 dukaaniq && adduser -S -u 10001 -G dukaaniq -h /app dukaaniq
WORKDIR /app
COPY --from=build --chown=dukaaniq:dukaaniq /app/.next/standalone ./
COPY --from=build --chown=dukaaniq:dukaaniq /app/.next/static ./.next/static
COPY --from=build --chown=dukaaniq:dukaaniq /app/public ./public
USER dukaaniq
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/login').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
CMD ["node", "server.js"]
