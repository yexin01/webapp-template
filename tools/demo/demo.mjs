#!/usr/bin/env node
/**
 * pnpm demo [--port <number>] [--empty]
 *
 * Opens the whole application on this machine, signed in, without an account at any provider. See README.md here.
 * DEMO_LOG=1 also prints what Clerk's script asks the stand-in.
 */
import { parseArgs } from "node:util";

import { maya } from "./people.mjs";
import { seed } from "./seed.mjs";
import { stack } from "./stack.mjs";

const { values } = parseArgs({ options: { port: { type: "string", default: "3300" }, empty: { type: "boolean", default: false } } });
const say = (text) => console.log(`demo: ${text}`);

const run = stack({ port: Number(values.port), say, log: process.env.DEMO_LOG ? say : undefined });
let ending = false;
/** Ends what runs, and then this process. The first call counts: Ctrl+C is often pressed twice. */
async function end(code, tell = () => {}) {
  if (ending) return;
  ending = true;
  tell("Stopping.");
  const failed = await run.stop().then(() => tell("Done: nothing of it runs, and its database is gone."), (error) => error);
  if (failed) console.error(`demo: ${failed.message}`);
  process.exit(failed ? 1 : code);
}
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => void end(0, say));

try {
  const demo = await run.start();
  if (!values.empty) {
    say("Adding sample data through the API.");
    await seed(demo);
  }
  const { LLM_MODE = "mock", LLM_MODEL } = process.env;
  const providers = LLM_MODE === "mock" ? "Every provider is mocked or off." : `The language model is ${LLM_MODEL}; every other provider is mocked or off.`;
  say(`Open ${demo.origin}/dashboard: you are ${maya.first} ${maya.last}. ${providers} Ctrl+C ends it.`);
  await demo.ended;
  await end(1);
} catch (error) {
  if (!ending) console.error(`demo: ${error.message}`);
  await end(1);
}
