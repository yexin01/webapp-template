/**
 * Getting a Docker image onto this machine. A registry refuses or drops a download now and then (public.ecr.aws limits
 * how much an address that is not signed in may download, and CI's runners share theirs), and `docker run` tries once:
 * `ensureImage` asks the next registry that has the image, then waits and tries again.
 */
import { setTimeout as delay } from "node:timers/promises";

/** The waits between the tries, in milliseconds: one try more than there are waits. */
export const PULL_WAITS_MS = [5_000, 15_000, 45_000];

/** What a registry or Docker says when the same download would fail again: no such image, or no right to it. */
const PERMANENT = /manifest unknown|: not found$|repository does not exist|repository name not known|invalid reference format|no matching manifest|pull access denied/im;

/** Supabase publishes its images in both, under one tag and one digest. */
const SUPABASE = ["ghcr.io/supabase/", "public.ecr.aws/supabase/"];

/**
 * The names to ask for an image: its own and, for one of Supabase's, its name in the other registry. Only a digest makes
 * the two one image, so an image that is named by its tag alone is asked for where its name says.
 */
export function namesOf(image) {
  const own = SUPABASE.find((registry) => image.startsWith(registry));
  if (!own || !/@sha256:[0-9a-f]{64}$/.test(image)) return [image];
  return [image, ...SUPABASE.filter((registry) => registry !== own).map((registry) => registry + image.slice(own.length))];
}

/**
 * Makes sure that an image is on this machine, and resolves with the name it has there: does nothing when it is, else
 * downloads it. `names` are the names of one image (`namesOf`), in the order they are asked. When every one failed, they
 * are asked again after each of `waits`, but for one that would fail the same way again; the last failure is thrown as
 * it is.
 * `run(command, args)` runs a program and rejects with an error that has its `output`; `signal` ends a wait.
 */
export async function ensureImage(names, { run, waits = PULL_WAITS_MS, log = console.log, sleep = delay, signal } = {}) {
  for (const image of names) {
    try {
      await run("docker", ["image", "inspect", "--format", "{{.Id}}", image]);
      return image;
    } catch {
      if (signal?.aborted) throw signal.reason;
    }
  }
  let asked = [...names];
  for (let attempt = 1; ; attempt++) {
    let failure;
    for (const image of [...asked]) {
      log(`Downloading ${image}${attempt === 1 ? "" : ` (try ${attempt} of ${waits.length + 1})`}`);
      try {
        await run("docker", ["pull", "--quiet", image]);
        return image;
      } catch (error) {
        if (signal?.aborted) throw error;
        failure = error;
        const said = String(error.output || error.message).trim();
        if (PERMANENT.test(said)) asked = asked.filter((name) => name !== image);
        log(`The download failed: ${said.split("\n").at(-1)}`);
      }
    }
    if (attempt > waits.length || asked.length === 0) throw failure;
    const wait = waits[attempt - 1];
    log(`Trying again in ${wait / 1000} s`);
    await sleep(wait, undefined, { signal });
  }
}
