#!/bin/sh
# Runs at every start of the dev container. The container's own Docker daemon starts in the background, after the
# command that brought the container up: wait for it, then start the database as the quick start does.
set -eu
wait=${DEVCONTAINER_DOCKER_WAIT:-60}
i=0
until docker info >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -ge "$wait" ]; then
    echo "The Docker daemon did not answer within $wait seconds (its log: /tmp/dockerd.log). Once it does: pnpm db:up" >&2
    exit 1
  fi
  sleep 1
done
pnpm db:up
