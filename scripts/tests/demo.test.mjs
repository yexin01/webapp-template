// The demo (REPO-21, tools/demo/README.md): the rules of its stand-in for Clerk, and what it gives the app. That every
// page opens with it is `pnpm test:demo`.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createPublicKey, verify } from "node:crypto";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import { createServer, request as ask } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { parseEnv } from "node:util";

import { PATH, standIn } from "../../tools/demo/clerk.mjs";
import { clerkComponents } from "../../tools/demo/components.mjs";
import { front } from "../../tools/demo/front.mjs";
import { accounts, jonas, maya, organization, portraits } from "../../tools/demo/people.mjs";
import { settings } from "../../tools/demo/stack.mjs";

const repo = path.resolve(import.meta.dirname, "../..");
const ORIGIN = "http://localhost:3300";
const script = async (name, file) => {
  if (file !== "clerk.browser.js") throw new Error("no such file");
  return Buffer.from(`// ${name}`);
};
const clerk = (origin = ORIGIN) => standIn({ origin, accounts, name: "Demo", script, portraits });

/** The claims of a token that `publicKey` signed, or undefined. */
function read(token, publicKey) {
  const [head, body, signature] = token.split(".");
  const good = verify("RSA-SHA256", Buffer.from(`${head}.${body}`), createPublicKey(publicKey), Buffer.from(signature, "base64url"));
  return good ? JSON.parse(Buffer.from(body, "base64url")) : undefined;
}
const session = (header) => /(?:^|; )__session=([^;]+)/.exec(header)?.[1];

/** Listens on a free port of the loopback interface until the test ends. */
async function listen(t, server) {
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  t.after(() => (server.closeAllConnections(), server.close()));
  return server.address().port;
}

/** The demo's front over an app that answers with the headers it was sent. */
async function demo(t) {
  const policy = { "content-security-policy": "default-src 'self'; upgrade-insecure-requests; script-src 'self'" };
  const app = await listen(t, createServer((request, response) => response.writeHead(200, policy).end(JSON.stringify({ url: request.url, headers: request.headers }))));
  const probe = createServer();
  const port = await listen(t, probe);
  await new Promise((done) => probe.close(done));
  const origin = `http://localhost:${port}`;
  const stand = clerk(origin);
  const server = await front({ origin, port: app, clerk: stand });
  assert.match(server.address().address, /^(127\.0\.0\.1|::1)$/, "others on the network reach the demo");
  t.after(() => (server.closeAllConnections(), server.close()));
  return { origin, port, stand };
}

test("a session token is signed by this run's key alone, for the demo's address and ten minutes", () => {
  const [one, other] = [clerk(), clerk()];
  const claims = read(one.token(jonas, organization), one.publicKey);
  assert.equal(claims.sub, jonas.id);
  assert.equal(claims.azp, ORIGIN);
  assert.deepEqual(claims.o, { id: organization, rol: "member", slg: "acme-studio" });
  assert.equal(claims.exp - claims.iat, 600);
  assert.equal(read(one.token(jonas, organization), other.publicKey), undefined, "another run's key accepts it");
});

test("the app is given every setting by the demo: not .env's, not the shell's, but a language model's", () => {
  const example = parseEnv(readFileSync(path.join(repo, ".env.example"), "utf8"));
  assert.ok(Object.keys(example).length > 80, "does this test still read the settings?");
  const model = (name) => name.startsWith("LLM_") || name === "ASSISTANT_RUN_SECONDS";
  // What a shell may hold beside the settings, and what each would change: the build, the database's address, Python.
  const others = ["NODE_ENV", "NODE_OPTIONS", "VERCEL_ENV", "PGHOSTADDR", "PGSSLMODE", "PYTHONPATH"];
  const outside = [...Object.keys(example), ...others].filter((name) => !model(name)).map((name) => [name, "from outside"]);
  const tools = { PATH: "/bin", HOME: "/home/me", UV_CACHE_DIR: "/cache", HTTPS_PROXY: "http://proxy.example", no_proxy: "localhost" };
  const given = settings({ APP_BASE_URL: ORIGIN }, { ...tools, LLM_MODEL: "mine", ASSISTANT_RUN_SECONDS: "600", ...Object.fromEntries(outside) });
  assert.deepEqual(others.filter((name) => name in given), []);
  assert.deepEqual(Object.keys(example).filter((name) => given[name] === undefined || given[name] === "from outside"), []);
  assert.equal(given.APP_BASE_URL, ORIGIN);
  assert.equal(given.LLM_MODEL, "mine");
  assert.equal(given.ASSISTANT_RUN_SECONDS, "600");
  assert.deepEqual(Object.fromEntries(Object.keys(tools).map((name) => [name, given[name]])), tools);
  assert.equal(given.SKIP_ROOT_ENV_FILE, "1"); // .env would fill in the empty ones (apps/api/tests/unit/test_deployed_layout.py)
  const modes = Object.entries(settings({}, {})).filter(([name]) => name.endsWith("_MODE"));
  assert.ok(modes.length > 8, "does this test still find the modes?");
  assert.deepEqual(modes.filter(([, mode]) => !["mock", "disabled"].includes(mode)), []);
});

test("the app gets the session of whoever is signed in, whatever the browser sent", async (t) => {
  const { origin, stand } = await demo(t);
  const cookies = async () => (await (await fetch(`${origin}/dashboard?a=1`, { headers: { cookie: "__session=mine; theme=dark; __client_uat_abc=1" } })).json()).headers.cookie;
  const sent = await cookies();
  assert.equal(read(session(sent), stand.publicKey).sub, maya.id);
  assert.match(sent, /(^|; )theme=dark(;|$)/);
  assert.doesNotMatch(sent, /mine|__client_uat_abc/);

  const signOut = (method) => fetch(`${origin}${PATH}/v1/client/sessions?_method=DELETE`, { method });
  assert.equal((await (await signOut("GET")).json()).response.sessions.length, 1, "a link signs the person out");
  const out = await signOut("POST");
  assert.deepEqual((await out.json()).response.sessions, []);
  assert.equal(session(await cookies()), undefined);
  await fetch(`${origin}${PATH}/v1/client/sign_ins`, { method: "POST", body: new URLSearchParams({ identifier: "anyone@example.com" }) });
  assert.equal(read(session(await cookies()), stand.publicKey).sub, maya.id);
});

test("a request by another name, or from another address's page, is refused by the app's part and by Clerk's", async (t) => {
  const { port } = await demo(t);
  const host = `localhost:${port}`;
  const page = { host, "sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors" };
  const link = { host, "sec-fetch-site": "cross-site", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document" };
  const neighbour = { host, "sec-fetch-site": "same-site" }; // a page on another port of localhost
  for (const path of ["/", `${PATH}/v1/client`]) {
    for (const [headers, method, status] of [
      [{ host: "attacker.example" }, "GET", 403],
      [{ host: `127.0.0.1:${port}` }, "GET", 403],
      [page, "GET", 403],
      [page, "POST", 403],
      [link, "POST", 403],
      [link, "GET", 200],
      [{ ...link, "sec-fetch-dest": "iframe" }, "GET", 403],
      [neighbour, "GET", 403],
      [neighbour, "POST", 403],
      [{ ...link, ...neighbour }, "GET", 200],
      [{ host, "sec-fetch-site": "same-origin" }, "POST", 200],
      [{ host }, "GET", 200],
    ]) {
      const answer = await new Promise((done, fail) => ask({ host: "localhost", port, path, method, headers }, done).on("error", fail).end());
      answer.resume();
      assert.equal(answer.statusCode, status, `${method} ${path} ${JSON.stringify(headers)}`);
    }
  }
});

test("a page's security policy reaches the browser as the app wrote it, but for the wish for https", async (t) => {
  const { origin } = await demo(t);
  assert.equal((await fetch(origin)).headers.get("content-security-policy"), "default-src 'self'; script-src 'self'");
});

test("what the stand-in has no answer for says so, and it serves no file but Clerk's", async (t) => {
  const { origin } = await demo(t);
  const unknown = await fetch(`${origin}${PATH}/v1/me/passwords`, { method: "POST" });
  assert.equal(unknown.status, 422);
  assert.match((await unknown.json()).errors[0].message, /needs an account/);
  const status = async (address) => (await fetch(`${origin}${PATH}${address}`)).status;
  assert.equal(await status("/npm/@clerk/clerk-js@6/dist/clerk.browser.js"), 200);
  assert.equal(await status("/npm/@clerk/clerk-js@6/dist/missing.js"), 404);
  for (const address of ["/npm/@clerk/clerk-js@6/dist/..%2f..%2fpackage.json", "/npm/@clerk/backend@3/dist/index.js"]) assert.equal(await status(address), 422, address);
  assert.equal(await status(`/portraits/${maya.id}.svg`), 200);
});

test("an organization's members are the made-up people in it, and no one can be added", async (t) => {
  const { origin } = await demo(t);
  const members = `${origin}${PATH}/v1/organizations/${organization}/memberships`;
  const { response } = await (await fetch(members)).json();
  assert.deepEqual(response.data.map(({ role, public_user_data: { first_name: name } }) => [name, role]), [["Maya", "org:admin"], ["Jonas", "org:member"], ["Priya", "org:admin"]]);
  assert.equal((await fetch(members, { method: "POST" })).status, 422);
});

test("the API hears of the made-up people alone", async (t) => {
  const port = await listen(t, createServer(clerk().backend));
  const get = async (address) => {
    const response = await fetch(`http://127.0.0.1:${port}/v1/users/${address}`);
    return [response.status, await response.json()];
  };
  const [status, { data }] = await get(`${jonas.id}/organization_memberships`);
  assert.equal(status, 200);
  assert.deepEqual(data.map(({ role, organization: { id } }) => [id, role]), [[organization, "org:member"]]);
  assert.equal((await get("user_someoneElse"))[0], 404);
  // An address that is none must not end the process, and with it the demo.
  const odd = await new Promise((done, fail) => ask({ host: "127.0.0.1", port, path: "//[" }, done).on("error", fail).end());
  assert.equal((odd.resume(), odd.statusCode), 404);
});

test("Clerk's components are taken only with the checksum that is written down, and nothing of others stays", async (t) => {
  const root = mkdtempSync(path.join(tmpdir(), "demo-test-"));
  t.after(() => rmSync(root, { recursive: true }));
  const asked = [];
  t.mock.method(globalThis, "fetch", async (url) => (asked.push(String(url)), new Response("another package")));
  await assert.rejects(clerkComponents(root, () => {}), /checksum/);
  assert.equal(asked.length, 1);
  assert.match(asked[0], /^https:\/\/registry\.npmjs\.org\/@clerk\/ui\/-\/ui-[\d.]+\.tgz$/);
  const cache = path.join(root, "node_modules/.cache/demo");
  assert.deepEqual(existsSync(cache) ? readdirSync(cache) : [], []);
});

test("nothing of the application knows of the demo", () => {
  const places = ["apps", "packages", "supabase", "docker", "docker-compose.yml", "vercel.json"];
  const search = (words) => spawnSync("git", ["grep", "-lE", words, "--", ...places], { cwd: repo, encoding: "utf8" });
  assert.equal(search("clerk").status, 0, "does this test still search the application?");
  const found = search("tools/demo|demo\\.invalid");
  assert.equal(found.status, 1, found.stdout || found.stderr); // 1: git grep found nothing
});
