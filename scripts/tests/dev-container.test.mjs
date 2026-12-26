import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

/**
 * The dev container (REPO-20): `.devcontainer/` gives a contributor or a cloud agent the quick start's toolchain and
 * a database. Its versions are the repository's own, what it downloads is pinned, its first run is the documented
 * bootstrap, and its start waits for its Docker daemon before it starts the database. That it builds is not proven
 * here: see dev-docs/evidence/ for the run. An app's owner may delete the folder; that the template has it is
 * agent-entry.test.mjs's to hold.
 */
const repo = path.resolve(import.meta.dirname, "../..");
const read = (rel) => readFileSync(path.join(repo, rel), "utf8");

const there = existsSync(path.join(repo, ".devcontainer/devcontainer.json"));
const container = { skip: !there && "no .devcontainer/" };
const config = there ? JSON.parse(read(".devcontainer/devcontainer.json")) : {};
const dockerfile = there ? read(".devcontainer/Dockerfile") : "";
const manifest = JSON.parse(read("package.json"));

/** The images of the Dockerfile's FROM lines, by repository name. */
const images = new Map([...dockerfile.matchAll(/^FROM (\S+)/gm)].map(([, image]) => [image.split(":")[0], image]));
const tagOf = (name) => {
  const image = images.get(name);
  assert.ok(image, `no FROM ${name} in .devcontainer/Dockerfile`);
  return image.slice(name.length + 1).split("@")[0];
};

test("every image and feature is pinned to a version and a digest", container, () => {
  assert.equal(images.size, [...dockerfile.matchAll(/^FROM /gm)].length, "one FROM per image");
  assert.ok(images.size > 0);
  for (const image of images.values()) assert.match(image, /^[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}$/, image);
  assert.equal(config.build.dockerfile, "Dockerfile");
  assert.ok(!("image" in config), "an image beside the Dockerfile would not be built");
  const features = Object.keys(config.features);
  for (const feature of features) assert.match(feature, /^ghcr\.io\/[\w./-]+:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}$/, feature);
  // `pnpm db:up` needs a Docker daemon whose ports are on the container's own 127.0.0.1.
  assert.ok(features.some((feature) => feature.startsWith("ghcr.io/devcontainers/features/docker-in-docker:")));
});

test("Node is the major of .nvmrc, and at least what package.json asks", container, () => {
  const [major, minor] = tagOf("node").split(/[.-]/).map(Number);
  assert.equal(String(major), read(".nvmrc").trim());
  const [, wantedMajor, wantedMinor] = /^>=(\d+)\.(\d+)$/.exec(manifest.engines.node).map(Number);
  assert.ok(major > wantedMajor || (major === wantedMajor && minor >= wantedMinor), `${major}.${minor} is below ${manifest.engines.node}`);
});

test("pnpm is the release package.json names", container, () => {
  const installed = [...dockerfile.matchAll(/\bpnpm@(\d+\.\d+\.\d+)\b/g)].map(([, version]) => version);
  assert.deepEqual(installed, [manifest.packageManager.replace(/^pnpm@/, "")]);
});

test("uv is the release CI installs", container, () => {
  const workflow = read(".github/workflows/ci.yml");
  // Each setup-uv step names its version under `with:`.
  const versions = [...workflow.matchAll(/uses: astral-sh\/setup-uv@.*\n\s+with:\n\s+version: "([\d.]+)"/g)].map(([, version]) => version);
  assert.equal(versions.length, [...workflow.matchAll(/uses: astral-sh\/setup-uv@/g)].length, "every setup-uv step names a version");
  assert.deepEqual([...new Set(versions)], [tagOf("astral/uv")]);
});

test("gitleaks is the image the commit hook pins, in the container as a command", container, () => {
  const hook = /^GITLEAKS_IMAGE="([^"]+)"$/m.exec(read("scripts/git-hooks/pre-commit"))[1];
  assert.equal(images.get("zricethezav/gitleaks"), hook);
  assert.match(dockerfile, /^COPY --from=gitleaks \/usr\/bin\/gitleaks \/usr\/local\/bin\/gitleaks$/m);
});

test("the first run is the documented bootstrap and nothing else", container, () => {
  // CI=true: where the folder was installed on the contributor's machine, pnpm would otherwise stop to ask before it
  // replaces node_modules, and no one is there to answer (ERR_PNPM_ABORTED_REMOVE_MODULES_DIR_NO_TTY).
  assert.equal(config.postCreateCommand, "CI=true pnpm bootstrap");
  assert.ok("bootstrap" in manifest.scripts);
  assert.ok(read("docs/setup.md").includes("pnpm bootstrap"));
  // initializeCommand would run on the contributor's own machine; the others would be a first run of their own.
  for (const hook of ["initializeCommand", "onCreateCommand", "updateContentCommand", "postAttachCommand"]) assert.ok(!(hook in config), `${hook} is set`);
});

test("the ports the app serves in development are forwarded", container, () => {
  const web = /--port (\d+)/.exec(JSON.parse(read("apps/web/package.json")).scripts.dev)[1];
  const api = /--port (\d+)/.exec(manifest.scripts["dev:api"])[1];
  assert.deepEqual(config.forwardPorts, [Number(web), Number(api)]);
});

/**
 * Runs the start script with a `docker` that answers only from its `ready`th call on, and a `pnpm` that records what
 * it was asked. `ready` 0: the daemon never answers.
 */
function start(ready, waitSeconds) {
  const dir = mkdtempSync(path.join(tmpdir(), "devcontainer-start-"));
  try {
    const fake = (name, body) => {
      writeFileSync(path.join(dir, name), `#!/bin/sh\n${body}\n`);
      chmodSync(path.join(dir, name), 0o755);
    };
    fake("docker", `echo "docker $*" >>"${dir}/calls"\n[ ${ready} -gt 0 ] && [ "$(grep -c '^docker info' "${dir}/calls")" -ge ${ready} ]`);
    fake("pnpm", `echo "pnpm $*" >>"${dir}/calls"`);
    const [shell, script] = config.postStartCommand.split(" ");
    const run = spawnSync(shell, [path.join(repo, script)], {
      encoding: "utf8",
      env: { PATH: `${dir}:${process.env.PATH}`, DEVCONTAINER_DOCKER_WAIT: String(waitSeconds) },
      timeout: 30_000,
    });
    const calls = existsSync(path.join(dir, "calls")) ? readFileSync(path.join(dir, "calls"), "utf8").trim().split("\n") : [];
    return { ...run, calls };
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

const posix = { skip: container.skip || (process.platform === "win32" && "a POSIX shell runs it, inside the container") };

test("each start waits for the container's Docker daemon, then starts the database", posix, () => {
  const run = start(3, 10);
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(run.calls, ["docker info", "docker info", "docker info", "pnpm db:up"]);
  assert.ok("db:up" in manifest.scripts);
});

test("a daemon that never answers ends the start with what to do, and nothing else is run", posix, () => {
  const run = start(0, 2);
  assert.equal(run.status, 1);
  assert.match(run.stderr, /Docker daemon.*pnpm db:up/s);
  assert.ok(run.calls.every((call) => call === "docker info"), run.calls.join(", "));
});

test("Dependabot proposes updates of the container's images, and not of Node's major", container, () => {
  const config = read(".github/dependabot.yml");
  const entry = config.split(/^ {2}- package-ecosystem: /m).find((block) => block.startsWith("docker\n") && /^ {4}directory: \/\.devcontainer$/m.test(block));
  assert.ok(entry, "no docker entry for /.devcontainer");
  assert.match(entry, /dependency-name: "node"\n\s+update-types: \["version-update:semver-major"\]/);
});
