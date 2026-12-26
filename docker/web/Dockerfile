# The web app's image (docs/features/docker.md, spec §10.24). The build context is the repository root, and
# Dockerfile.dockerignore beside this file lets in only what the build needs.
#
# The web app runs as `next build` and `next start`, which read next.config.ts as they do on a development machine: the
# image changes nothing about the Vercel build. What the build fixes into the browser bundle and the configuration are
# build arguments, all public values; the one secret the app needs, CLERK_SECRET_KEY, is given when it runs.
# API_ORIGIN unset keeps the development default, http://127.0.0.1:8000: the API shares the web app's network.
#
# A build behind a company proxy or with its own certificate authority: the standard proxy variables are build
# arguments, and the certificates are the secret `extra-ca`. Neither reaches a layer of an image (see compose.yaml).

FROM node:24.24.0-trixie-slim@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6 AS base
ENV NEXT_TELEMETRY_DISABLED=1

# pnpm at the version package.json names, from a tarball whose hash is pinned here.
FROM base AS pnpm
RUN --mount=type=secret,id=extra-ca,required=false <<EOF
set -eu
if [ -s /run/secrets/extra-ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra-ca; fi
cd /tmp
npm pack --silent pnpm@10.34.10
echo "d3f54fd81d194586d220d5aeb3989e627aa3cd0ad8a26162bae2a4a6e0a4178d5e99056d8d33f63034b0633da942c7f59f843baba3716a9837a826c9aaa01e4a  pnpm-10.34.10.tgz" | sha512sum --check --strict -
npm install --global --no-audit --no-fund ./pnpm-10.34.10.tgz
rm -rf pnpm-10.34.10.tgz /root/.npm
EOF
WORKDIR /srv
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
COPY apps/web/package.json apps/web/

FROM pnpm AS deps
RUN --mount=type=secret,id=extra-ca,required=false <<EOF
set -eu
if [ -s /run/secrets/extra-ca ]; then export NODE_EXTRA_CA_CERTS=/run/secrets/extra-ca; fi
pnpm install --frozen-lockfile --filter 'web...'
EOF

# What `next start` needs: the production dependencies alone, from the packages `deps` downloaded.
FROM deps AS prod-deps
RUN rm -rf node_modules apps/web/node_modules && CI=true pnpm install --frozen-lockfile --prod --offline --filter 'web...'

FROM deps AS build
# What the build reads (apps/web/src/lib/env.server.ts). A change to one needs a new build.
ARG APP_ENV APP_BASE_URL CLERK_AUTHORIZED_PARTIES NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY CLERK_JWT_KEY API_ORIGIN
# pack:stripe:start
ARG STRIPE_CUSTOM_DOMAIN
# pack:stripe:end
# pack:files:start
ARG FILES_MODE NEXT_PUBLIC_FILES_ORIGIN
# pack:files:end
# pack:posthog:start
ARG ANALYTICS_MODE NEXT_PUBLIC_POSTHOG_KEY NEXT_PUBLIC_POSTHOG_HOST
# pack:posthog:end
# pack:sentry:start
ARG ERROR_REPORTING_MODE NEXT_PUBLIC_SENTRY_DSN SENTRY_TRACES_SAMPLE_RATE
# pack:sentry:end
COPY apps/web apps/web
COPY scripts/check-bundle-secrets.mjs scripts/
# pack:api-keys:start
# The API's document, which the reference's pages are built from (docs/features/api-keys.md).
COPY packages/contracts/openapi.json packages/contracts/
# pack:api-keys:end
WORKDIR /srv/apps/web
# A container is a deployment, as the API treats it: without Vercel's variables nothing else says so, and the web app
# would take the rules of a development machine (placeholder Clerk keys accepted, plain-HTTP API).
# The bundle secret scan of the Vercel build (ENV-07) runs here too: a secret-shaped string in the bundle fails it.
# The tests and test helpers go after the build, which type-checks them with the rest.
RUN <<EOF
set -eu
case "${APP_ENV:-}" in
  preview | production) ;;
  *) echo "APP_ENV must be preview or production: a container is a deployment." >&2; exit 1 ;;
esac
node_modules/.bin/next build
node ../../scripts/check-bundle-secrets.mjs
rm -rf .next/cache
mkdir -p .next/cache public
find src -type f \( -name '*.test.ts' -o -name '*.test.tsx' -o -name '*.testing.ts' -o -name '*.testing.tsx' \) -delete
EOF

FROM base AS web
# The same values as the build's, for `next start`, which validates the configuration again (ENV-03).
ARG APP_ENV APP_BASE_URL CLERK_AUTHORIZED_PARTIES NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY CLERK_JWT_KEY API_ORIGIN
ENV APP_ENV=$APP_ENV APP_BASE_URL=$APP_BASE_URL CLERK_AUTHORIZED_PARTIES=$CLERK_AUTHORIZED_PARTIES \
    NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY=$NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY CLERK_JWT_KEY=$CLERK_JWT_KEY \
    API_ORIGIN=$API_ORIGIN
# pack:stripe:start
ARG STRIPE_CUSTOM_DOMAIN
ENV STRIPE_CUSTOM_DOMAIN=$STRIPE_CUSTOM_DOMAIN
# pack:stripe:end
# pack:files:start
ARG FILES_MODE NEXT_PUBLIC_FILES_ORIGIN
ENV FILES_MODE=$FILES_MODE NEXT_PUBLIC_FILES_ORIGIN=$NEXT_PUBLIC_FILES_ORIGIN
# pack:files:end
# pack:posthog:start
ARG ANALYTICS_MODE NEXT_PUBLIC_POSTHOG_KEY NEXT_PUBLIC_POSTHOG_HOST
ENV ANALYTICS_MODE=$ANALYTICS_MODE NEXT_PUBLIC_POSTHOG_KEY=$NEXT_PUBLIC_POSTHOG_KEY \
    NEXT_PUBLIC_POSTHOG_HOST=$NEXT_PUBLIC_POSTHOG_HOST
# pack:posthog:end
# pack:sentry:start
ARG ERROR_REPORTING_MODE NEXT_PUBLIC_SENTRY_DSN SENTRY_TRACES_SAMPLE_RATE
ENV ERROR_REPORTING_MODE=$ERROR_REPORTING_MODE NEXT_PUBLIC_SENTRY_DSN=$NEXT_PUBLIC_SENTRY_DSN \
    SENTRY_TRACES_SAMPLE_RATE=$SENTRY_TRACES_SAMPLE_RATE
# pack:sentry:end
WORKDIR /srv
COPY --from=prod-deps /srv/node_modules ./node_modules
COPY --from=prod-deps /srv/apps/web/node_modules ./apps/web/node_modules
COPY --from=build /srv/package.json /srv/pnpm-workspace.yaml ./
COPY --from=build /srv/apps/web/package.json /srv/apps/web/next.config.ts /srv/apps/web/tsconfig.json ./apps/web/
COPY --from=build /srv/apps/web/.next ./apps/web/.next
COPY --from=build /srv/apps/web/public ./apps/web/public
COPY --from=build /srv/apps/web/src ./apps/web/src
WORKDIR /srv/apps/web
ENV NODE_ENV=production
# The image's own `node` user, by number.
USER 1000:1000
EXPOSE 3000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=5 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:'+(process.env.PORT||3000)+'/',{redirect:'manual',signal:AbortSignal.timeout(4000)}).then(r=>process.exit(r.status<400?0:1),()=>process.exit(1))"]
CMD ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "0.0.0.0"]
