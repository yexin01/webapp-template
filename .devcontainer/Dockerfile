# The development container (REPO-20): the toolchain the quick start asks for. devcontainer.json adds a Docker
# daemon of its own (the docker-in-docker feature), which `pnpm db:up` needs, and runs `pnpm bootstrap`, with which
# uv downloads Python 3.12.13. Every image is pinned by digest, and scripts/tests/dev-container.test.mjs holds the
# versions to the repository's own pins: .nvmrc, package.json, CI's uv and the commit hook's gitleaks.
FROM node:24.24.0-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS node
# The same image as ghcr.io/astral-sh/uv, which uv's documentation names, under one digest (checked 2026-12-26).
FROM astral/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 AS uv
FROM zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f AS gitleaks

FROM mcr.microsoft.com/devcontainers/base:3.0.14-noble@sha256:88171bb581e19bbb45db77a16a3a5475e2f9ddce025b044c2e5a69a6a1e24fa1
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=uv /uv /uvx /usr/local/bin/
COPY --from=gitleaks /usr/bin/gitleaks /usr/local/bin/gitleaks
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && npm install --global pnpm@10.34.10
