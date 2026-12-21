/**
 * What `pnpm dev` and `pnpm check:setup` do before they start anything: let each integration that needs it
 * prepare the API's environment for this run (PREPARATIONS), then run the configuration preflight with that
 * environment.
 */
import { prepareWebhooks } from "./dev-stripe.mjs"; // pack:stripe
import { effectiveEnv } from "./env.mjs";
import { describeFailure, runPreflight } from "./preflight.mjs";

/**
 * Each integration's step before the preflight, in order: `({ env, base, log, options })` resolves to
 * `{ apiEnv, ...fields }`. `env` is the effective environment (the process's over .env), `log` prefixes the
 * command, and `options` are the caller's other options. `apiEnv` holds what only the API process gets for this
 * run; the other fields join the result. One per line: an integration's step goes with its pack.
 */
export const PREPARATIONS = [];
PREPARATIONS.push(prepareWebhooks); // pack:stripe

/**
 * @returns {Promise<{ok: boolean, apiEnv: Record<string, string>}>} and the fields the preparations add.
 * `apiEnv` holds what only the API process gets. Messages go to `log`.
 */
export async function prepareLocalEnv({
  root,
  command,
  requireClerk = false,
  log = console.error,
  base = process.env,
  preflight = runPreflight,
  preparations = PREPARATIONS,
  ...options
}) {
  const env = effectiveEnv(root, base);
  const apiEnv = {};
  const fields = {};
  for (const prepare of preparations) {
    const { apiEnv: variables = {}, ...more } = await prepare({ env, base, log: (line) => log(`${command}: ${line}`), options });
    Object.assign(apiEnv, variables);
    Object.assign(fields, more);
  }

  const checked = await preflight({
    root,
    env: { ...env, ...apiEnv },
    childEnv: { ...base, ...apiEnv },
    requireClerk,
  });
  for (const warning of checked.warnings) log(`${command}: ${warning}`);
  if (!checked.ok) log(describeFailure(command, checked.problems));
  return { ok: checked.ok, apiEnv, ...fields };
}
