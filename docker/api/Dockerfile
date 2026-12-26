# The API's images (docs/features/docker.md, spec §10.24). The build context is the repository root, and
# Dockerfile.dockerignore beside this file lets in only what the images hold.
#
#   api       (the default target) the running API, laid out as a deployed bundle: index.py and app/, no checkout and
#             no .env, so the rules of a deployment hold (APP_ENV is required, and local is refused).
#   migrate   the same code and dependencies laid out as a checkout, with the migrations: applies them, lets the API's
#             login in, and ends.
#
# A build behind a company proxy or with its own certificate authority: the standard proxy variables are build
# arguments, and the certificates are the secret `extra-ca`. Neither reaches a layer of an image (see compose.yaml).

FROM python:3.12.13-slim-trixie@sha256:229a2c5bfa27522db7815ea81f9bed70af17ccb9de9fc7ad142b1877b5830d36 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# A numeric user, so that a platform can tell it is not root. It owns nothing: the code is read-only to it.
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home --home-dir /nonexistent app

# The dependencies, from the lockfile alone, so that a change to the code does not install them again.
FROM base AS venv
COPY apps/api/pyproject.toml apps/api/uv.lock /build/
# uv is installed from a wheel whose hash is pinned here (x86-64 and arm64), and reads the lockfile's own hashes.
# The certificates, where the build is given any, are joined with the system's in memory and never written to a layer.
RUN --mount=type=secret,id=extra-ca,required=false --mount=type=tmpfs,target=/work <<EOF
set -eu
if [ -s /run/secrets/extra-ca ]; then
  cat /etc/ssl/certs/ca-certificates.crt /run/secrets/extra-ca > /work/ca.crt
  export SSL_CERT_FILE=/work/ca.crt PIP_CERT=/work/ca.crt
fi
printf 'uv==0.13.14 --hash=sha256:%s --hash=sha256:%s\n' \
  85c4e2d5f0523ada5960ac12795462083e0b5a28a32498637563704d7bff4632 \
  98ca7cfb83b47c85dd565ff4f208d35abdfaca98c62ed71a49262108ee51b63d > /work/uv.txt
pip install --quiet --no-cache-dir --require-hashes --requirement /work/uv.txt
cd /build
UV_PROJECT_ENVIRONMENT=/opt/venv UV_CACHE_DIR=/work/uv-cache UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
  uv sync --frozen --no-dev --group container --no-install-project --compile-bytecode --python /usr/local/bin/python3.12
EOF

FROM base AS migrate
COPY --from=venv /opt/venv /opt/venv
# The layout of a checkout: the migration runner reads supabase/migrations/ from the folder that pnpm-workspace.yaml marks.
COPY pnpm-workspace.yaml /srv/pnpm-workspace.yaml
COPY apps/api/app /srv/apps/api/app
COPY supabase/migrations /srv/supabase/migrations
WORKDIR /srv/apps/api
ENV PATH=/opt/venv/bin:$PATH
USER 10001:10001
# api-login runs on every start, so that a new API_DB_PASSWORD takes effect.
CMD ["sh", "-c", "python -m app.cli migrate && python -m app.cli api-login"]

FROM base AS api
COPY --from=venv /opt/venv /opt/venv
COPY apps/api/index.py /srv/index.py
COPY apps/api/app /srv/app
# The job scheduler of the compose stack, and the schedule it reads: the crons of vercel.json, the only copy.
COPY docker/api/scheduler.py /srv/scheduler.py
COPY vercel.json /srv/vercel.json
RUN python -m compileall -q /srv
WORKDIR /srv
# uvicorn reads UVICORN_HOST and UVICORN_PORT, and WEB_CONCURRENCY for the number of processes (one unless set).
ENV PATH=/opt/venv/bin:$PATH UVICORN_HOST=0.0.0.0 UVICORN_PORT=8000
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=5 \
  CMD ["python", "-c", "import os,urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:'+os.environ.get('UVICORN_PORT','8000')+'/api/v1/health', timeout=4)"]
# A container is a deployment. The API refuses APP_ENV=local, or none, in a bundle like this one; `test`, which Vercel's
# variables rule out there, is refused here. No access log: a query string may hold a token, and the API's own log lines
# say what happened.
CMD ["sh", "-c", "case \"${APP_ENV:-}\" in preview|production) exec uvicorn index:app --no-access-log ;; *) echo 'APP_ENV must be preview or production: a container is a deployment.' >&2; exit 1 ;; esac"]
