/**
 * The way out of the fence: an HTTP proxy on this machine that tunnels to the hosts a repository's configuration
 * names (the package registries) and to nothing else. A command in the fence reaches no address but this machine's,
 * and is told of the proxy by the variables that package managers read (`HTTPS_PROXY` and the others: fence.mjs).
 *
 * It takes CONNECT to port 443 only. What passes is TLS between the command and the host: the proxy sees the host's
 * name and nothing more, and looks the name up itself, so the fence needs no name server. A name that leads back to
 * this machine is not followed: the command would reach, through the proxy, a port that the fence refuses it.
 */
import { lookup } from "node:dns";
import { createServer } from "node:http";
import { BlockList, connect } from "node:net";
import { networkInterfaces } from "node:os";

const HTTPS_PORT = 443;
/** How long a host may take to answer before the command is told that it does not. */
const CONNECT_TIMEOUT_MS = 30_000;

/** Whether `host` is one of `hosts`: the same name, or, for `*.example.com`, a name below it. */
export function hostAllowed(host, hosts) {
  const wanted = host.toLowerCase().replace(/\.$/, "");
  return hosts.some((entry) => (entry.startsWith("*.") ? wanted.endsWith(entry.slice(1)) && wanted.length > entry.length - 1 : wanted === entry));
}

/** The addresses of this machine and of its link: loopback, "this host", and link-local (where a cloud's metadata is). */
const LOCAL = new BlockList();
for (const [address, prefix] of [["127.0.0.0", 8], ["0.0.0.0", 8], ["169.254.0.0", 16]]) LOCAL.addSubnet(address, prefix, "ipv4");
for (const [address, prefix] of [["::1", 128], ["::", 128], ["fe80::", 10]]) LOCAL.addSubnet(address, prefix, "ipv6");

const family = (address) => (address.includes(":") ? "ipv6" : "ipv4");

/**
 * Whether `address` (IPv4, or IPv6, one that holds an IPv4 address included) is of this machine or its link: one of
 * those above, or one that an interface of this machine has now (`interfaces` stands in for os.networkInterfaces in a
 * test), by which a service that listens on every address is reached too.
 */
export function isLocalAddress(address, interfaces = networkInterfaces) {
  if (LOCAL.check(address, family(address))) return true;
  const own = new BlockList();
  for (const entry of Object.values(interfaces()).flat()) own.addAddress(entry.address, family(entry.address));
  return own.check(address, family(address));
}

/** `lookup`, for a connection to an allowed host: a name with an address of this machine is an error. `resolve` stands in for dns.lookup in a test, `interfaces` as for isLocalAddress. */
export const lookupElsewhere = (resolve = lookup, interfaces = networkInterfaces) => (host, options, done) =>
  resolve(host, options, (error, found, family) => {
    if (error) return done(error);
    const addresses = Array.isArray(found) ? found.map((entry) => entry.address) : [found];
    if (addresses.some((address) => isLocalAddress(address, interfaces))) return done(new Error(`${host} leads to this machine`));
    done(null, found, family);
  });

/** `host:port` as CONNECT gives it: `{host, port}`, or null when it is not that. */
function targetOf(text) {
  const found = /^([A-Za-z0-9.-]+):(\d{1,5})$/.exec(text ?? "");
  return found === null ? null : { host: found[1], port: Number(found[2]) };
}

/**
 * Starts the proxy for `hosts` on a free port of 127.0.0.1: resolves to `{port, refused, close}`. `refused` is a Map
 * from each `host:port` that was asked for and is not allowed to how often it was. `close()` ends every tunnel and
 * resolves when the port is given back. `dial` (for a test) opens the connection to an allowed host.
 */
export async function startProxy({ hosts, dial = connect }) {
  const refused = new Map();
  const open = new Set();
  const track = (socket) => {
    open.add(socket);
    socket.on("error", () => socket.destroy());
    socket.once("close", () => open.delete(socket));
  };
  const refuse = (what) => refused.set(what, (refused.get(what) ?? 0) + 1);

  const server = createServer((request, response) => {
    refuse(request.url ?? "");
    response.writeHead(403, { "content-type": "text/plain", connection: "close" }).end("the factory's fence takes https only, through CONNECT\n");
  });
  server.on("connection", track);
  server.on("clientError", (_error, socket) => socket.destroy());
  server.on("connect", (request, socket, head) => {
    const target = targetOf(request.url);
    if (target === null || target.port !== HTTPS_PORT || !hostAllowed(target.host, hosts)) {
      refuse(request.url ?? "");
      socket.end("HTTP/1.1 403 Forbidden\r\nconnection: close\r\n\r\n");
      return;
    }
    const upstream = dial({ host: target.host, port: target.port, lookup: lookupElsewhere() });
    track(upstream);
    upstream.setTimeout(CONNECT_TIMEOUT_MS, () => upstream.destroy());
    let connected = false;
    upstream.once("connect", () => {
      connected = true;
      upstream.setTimeout(0);
      socket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
      if (head.length > 0) upstream.write(head);
      upstream.pipe(socket);
      socket.pipe(upstream);
    });
    upstream.once("close", () => (connected ? socket.destroy() : socket.end("HTTP/1.1 502 Bad Gateway\r\nconnection: close\r\n\r\n")));
    socket.once("close", () => upstream.destroy());
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  return {
    port: server.address().port,
    refused,
    async close() {
      const closed = new Promise((resolve) => server.close(resolve));
      for (const socket of open) socket.destroy();
      await closed;
    },
  };
}
