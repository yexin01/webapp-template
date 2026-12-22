/**
 * Getting a Docker image onto this machine. A registry refuses or drops a download now and then (public.ecr.aws limits
 * how often an address that is not signed in may ask), and `docker run` tries once: `ensureImage` waits and tries again.
 */
import { setTimeout as delay } from "node:timers/promises";

/** The waits between the tries, in milliseconds: one try more than there are waits. */
export const PULL_WAITS_MS = [5_000, 15_000, 45_000];

/** What a registry or Docker says when the same download would fail again: no such image, or no right to it. */
const PERMANENT = /manifest unknown|: not found$|repository does not exist|repository name not known|invalid reference format|no matching manifest|pull access denied/im;

/**
 * Makes sure that `image` is on this machine: does nothing when it is, else downloads it. A download that fails is
 * tried again after each of `waits`, unless it would fail the same way again; the last failure is thrown as it is.
 * `run(command, args)` runs a program and rejects with an error that has its `output`; `signal` ends a wait.
 */
export async function ensureImage(image, { run, waits = PULL_WAITS_MS, log = console.log, sleep = delay, signal } = {}) {
  try {
    await run("docker", ["image", "inspect", "--format", "{{.Id}}", image]);
    return;
  } catch {
    if (signal?.aborted) throw signal.reason;
  }
  for (let attempt = 1; ; attempt++) {
    log(`Downloading ${image}${attempt === 1 ? "" : ` (try ${attempt} of ${waits.length + 1})`}`);
    try {
      await run("docker", ["pull", "--quiet", image]);
      return;
    } catch (error) {
      const said = String(error.output || error.message).trim();
      if (signal?.aborted || attempt > waits.length || PERMANENT.test(said)) throw error;
      const wait = waits[attempt - 1];
      log(`The download failed: ${said.split("\n").at(-1)}\nTrying again in ${wait / 1000} s`);
      await sleep(wait, undefined, { signal });
    }
  }
}
