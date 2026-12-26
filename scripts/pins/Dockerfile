# Container images the repository uses without building them, written as FROM lines so that Dependabot (the
# `docker` entry in .github/dependabot.yml) proposes their updates. This file is never built. It was under .github/, where
# GitHub refused the pull request of each run that found an update (2026-12-19 and 2026-12-24).
#
# A pull request that changes a line here must make the same change where the image is used, or
# apps/api/tests/unit/test_update_pins.py fails:
# - gitleaks: GITLEAKS_IMAGE in scripts/git-hooks/pre-commit; in .github/workflows/ci.yml, GITLEAKS_VERSION
#   and GITLEAKS_SHA256 (the linux_x64 tarball's line in the release's checksums file).
#   The dev container copies the binary from the same image (.devcontainer/Dockerfile, scripts/tests/dev-container.test.mjs).
# - Supabase's PostgreSQL: the default IMAGE of scripts/test-supabase-image.mjs (`pnpm test:supabase`).
# The digest decides which image runs: a tag moves together with its digest.
FROM zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
FROM ghcr.io/supabase/postgres:17.12.0.013@sha256:1609fec2bcbc10119c7d67684ac7f8e673c32eab4abdf04e3603bb6cfe844138
