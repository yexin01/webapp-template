import assert from "node:assert/strict";
import { createServer, connect } from "node:net";
import { networkInterfaces } from "node:os";
import test from "node:test";

import { hostAllowed, isLocalAddress, lookupElsewhere, startProxy } from "../lib/proxy.mjs";

/** A server on a free port of this machine that answers each line with the same line in upper case: `{port, connections}`. */
async function upperServer(t) {
  const connections = new Set();
  const server = createServer((socket) => {
    connections.add(socket);
    socket.on("close", () => connections.delete(socket));
    socket.on("error", () => {});
    socket.on("data", (chunk) => socket.write(chunk.toString().toUpperCase()));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  t.after(() => {
    for (const socket of connections) socket.destroy();
    server.close();
  });
  return { port: server.address().port, connections };
}

/** A proxy for `hosts`, closed after the test, whose allowed connections all go to `port` of this machine: `{proxy, dialled}`. */
async function proxyTo(t, { hosts, port }) {
  const dialled = [];
  const proxy = await startProxy({ hosts, dial: (target) => (dialled.push(target), connect({ host: "127.0.0.1", port })) });
  let closed = false;
  const close = proxy.close;
  proxy.close = () => ((closed = true), close());
  t.after(() => (closed ? undefined : proxy.close()));
  return { proxy, dialled };
}

/** Sends `text` to the proxy and resolves to a client: `until(pattern)` waits for its output to match, and `ended` resolves when it ends. */
function client(t, proxy, text) {
  const socket = connect({ host: "127.0.0.1", port: proxy.port });
  t.after(() => socket.destroy());
  let output = "";
  const waiting = new Set();
  const look = () => {
    for (const entry of waiting) if (entry.pattern.test(output)) (waiting.delete(entry), entry.resolve(output));
  };
  socket.on("data", (chunk) => ((output += chunk), look()));
  socket.on("error", () => {});
  const ended = new Promise((resolve) => socket.on("close", () => resolve(output)));
  socket.write(text);
  return { socket, ended, until: (pattern) => new Promise((resolve) => (waiting.add({ pattern, resolve }), look())) };
}
const CONNECT = (target) => `CONNECT ${target} HTTP/1.1\r\nHost: ${target}\r\n\r\n`;

test("hostAllowed: a name is itself, whatever its case; *.name is every name below it and not the name", () => {
  const hosts = ["registry.npmjs.org", "*.example.com"];
  for (const host of ["registry.npmjs.org", "REGISTRY.npmjs.org", "registry.npmjs.org.", "a.example.com", "a.b.example.com"]) assert.equal(hostAllowed(host, hosts), true, host);
  for (const host of ["npmjs.org", "registry.npmjs.org.evil.example", "xregistry.npmjs.org", "example.com", ".example.com", "badexample.com", ""]) assert.equal(hostAllowed(host, hosts), false, host);
  assert.equal(hostAllowed("registry.npmjs.org", []), false);
});

test("an allowed host is tunnelled to, on port 443, in both directions", async (t) => {
  const { port } = await upperServer(t);
  const { proxy, dialled } = await proxyTo(t, { hosts: ["registry.npmjs.org"], port });
  const c = client(t, proxy, `${CONNECT("registry.npmjs.org:443")}hello`);
  assert.match(await c.until(/HELLO/), /^HTTP\/1\.1 200 Connection Established\r\n\r\nHELLO$/, "what was sent with the request arrives too");
  c.socket.write("again");
  await c.until(/AGAIN/);
  assert.deepEqual(dialled.map(({ host, port: to }) => ({ host, port: to })), [{ host: "registry.npmjs.org", port: 443 }]);
  assert.equal(proxy.refused.size, 0);
});

test("an allowed name that leads back to this machine is not followed", async (t) => {
  // a machine with no interfaces of its own: which addresses a real one has is not the test's to choose
  const none = () => ({});
  for (const address of ["127.0.0.1", "127.9.9.9", "0.0.0.0", "169.254.169.254", "::1", "::", "fe80::1", "::ffff:127.0.0.1"]) assert.equal(isLocalAddress(address, none), true, address);
  for (const address of ["104.16.0.1", "10.0.0.7", "192.168.1.2", "2606:4700::1", "::ffff:104.16.0.1"]) assert.equal(isLocalAddress(address, none), false, address);
  const look = (found) => new Promise((resolve) => lookupElsewhere((_host, _options, done) => done(null, ...found), none)("registry.npmjs.org", {}, (error, ...rest) => resolve(error?.message ?? rest)));
  assert.deepEqual(await look(["104.16.0.1", 4]), ["104.16.0.1", 4]);
  assert.equal(await look(["127.0.0.1", 4]), "registry.npmjs.org leads to this machine");
  const both = [{ address: "104.16.0.1", family: 4 }, { address: "::1", family: 6 }];
  assert.equal(await look([both]), "registry.npmjs.org leads to this machine", "one of them is enough");
  assert.deepEqual(await look([both.slice(0, 1)]), [both.slice(0, 1), undefined]);
  // what the proxy connects with: localhost is a name of this machine whatever the configuration says
  const { port } = await upperServer(t);
  const { proxy, dialled } = await proxyTo(t, { hosts: ["localhost"], port });
  await client(t, proxy, CONNECT("localhost:443")).until(/HTTP/);
  assert.equal(await new Promise((resolve) => dialled[0].lookup("localhost", { all: true }, (error) => resolve(error?.message))), "localhost leads to this machine");
});

test("an address of this machine's own on a network is this machine, in every form of it", async () => {
  const interfaces = () => ({ lo0: [{ address: "127.0.0.1" }], en0: [{ address: "192.0.2.10" }, { address: "2001:db8::10" }] });
  for (const address of ["192.0.2.10", "::ffff:192.0.2.10", "2001:db8::10"]) assert.equal(isLocalAddress(address, interfaces), true, address);
  for (const address of ["192.0.2.11", "2001:db8::11"]) assert.equal(isLocalAddress(address, interfaces), false, address);
  const look = (address) => new Promise((resolve) => lookupElsewhere((_host, _options, done) => done(null, address, 4), interfaces)("laptop.example.com", {}, (error) => resolve(error?.message ?? "followed")));
  assert.equal(await look("192.0.2.10"), "laptop.example.com leads to this machine");
  assert.equal(await look("192.0.2.11"), "followed");
  // and what the proxy asks with no list given: the addresses this machine has now
  for (const { address } of Object.values(networkInterfaces()).flat()) assert.equal(isLocalAddress(address), true, address);
});

test("any other host, port or way of asking is refused, and counted by what was asked", async (t) => {
  const { port } = await upperServer(t);
  const { proxy, dialled } = await proxyTo(t, { hosts: ["registry.npmjs.org"], port });
  for (const target of ["evil.example:443", "evil.example:443", "registry.npmjs.org:22", "93.184.215.14:443", "[::1]:443", "registry.npmjs.org"]) {
    assert.match(await client(t, proxy, CONNECT(target)).ended, /^HTTP\/1\.1 403 /, target);
  }
  assert.match(await client(t, proxy, "GET http://registry.npmjs.org/x HTTP/1.1\r\nHost: registry.npmjs.org\r\n\r\n").ended, /^HTTP\/1\.1 403 /, "not in the clear");
  assert.deepEqual(dialled, [], "nothing was connected to");
  assert.equal(proxy.refused.get("evil.example:443"), 2);
  assert.deepEqual([...proxy.refused.keys()].sort(), ["93.184.215.14:443", "[::1]:443", "evil.example:443", "http://registry.npmjs.org/x", "registry.npmjs.org", "registry.npmjs.org:22"]);
});

test("a host that does not answer is a 502, and is not one that was refused", async (t) => {
  const { port, connections } = await upperServer(t);
  const { proxy } = await proxyTo(t, { hosts: ["registry.npmjs.org"], port: 1 });
  assert.match(await client(t, proxy, CONNECT("registry.npmjs.org:443")).ended, /^HTTP\/1\.1 502 /);
  assert.equal(proxy.refused.size, 0);
  assert.deepEqual([port > 0, connections.size], [true, 0]);
});

test("close ends the open tunnels and gives the port back", async (t) => {
  const { port, connections } = await upperServer(t);
  const { proxy } = await proxyTo(t, { hosts: ["registry.npmjs.org"], port });
  const c = client(t, proxy, `${CONNECT("registry.npmjs.org:443")}x`);
  await c.until(/X/);
  assert.equal(connections.size, 1);
  await proxy.close();
  await c.ended;
  const refused = await new Promise((resolve) => connect({ host: "127.0.0.1", port: proxy.port }).on("error", (error) => resolve(error.code)).on("connect", () => resolve("connected")));
  assert.equal(refused, "ECONNREFUSED");
});
