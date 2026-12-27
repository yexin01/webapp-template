/**
 * The address of the demo: Clerk's stand-in under /__clerk, the app for everything else. Every request to the app
 * carries the session of the person who is signed in, as Clerk's cookies would.
 */
import { createServer, request as ask } from "node:http";

import { PATH } from "./clerk.mjs";

const HOP_BY_HOP = ["connection", "keep-alive", "transfer-encoding", "upgrade"];

/**
 * Whether a request comes from another address's page, or by another name that was made to point here: it would be
 * answered as the person who is signed in. A page on another port of localhost is "same-site". A link from elsewhere
 * may open a page, in the window itself and not in a frame.
 */
function foreign({ method, headers }, host) {
  const link = method === "GET" && headers["sec-fetch-mode"] === "navigate" && headers["sec-fetch-dest"] === "document";
  return headers.host !== host || (["cross-site", "same-site"].includes(headers["sec-fetch-site"]) && !link);
}

/** Listens at `origin` and forwards to the web app on `port`. Resolves with the server. */
export function front({ origin, port, clerk }) {
  const { host, hostname, port: own } = new URL(origin);
  const server = createServer((request, response) => {
    if (foreign(request, host)) return void response.writeHead(403).end(`The demo answers at ${origin} only.\n`);
    if (request.url.startsWith(`${PATH}/`)) {
      return void clerk.frontend(request, response).catch((error) => {
        console.error(`demo: ${error.message}`);
        response.destroy();
      });
    }
    const headers = { ...request.headers, cookie: clerk.cookies(request.headers.cookie) };
    const forwarded = ask({ host: "localhost", port, method: request.method, path: request.url, headers }, (answer) => {
      const kept = Object.fromEntries(Object.entries(answer.headers).filter(([name]) => !HOP_BY_HOP.includes(name)));
      // There is no https here, and Safari would ask for it on localhost too.
      const policy = kept["content-security-policy"];
      if (policy) kept["content-security-policy"] = policy.replace(/;?\s*upgrade-insecure-requests/, "");
      response.writeHead(answer.statusCode, kept);
      answer.pipe(response);
    });
    forwarded.on("error", () => (response.headersSent ? response.destroy() : response.writeHead(502).end("The app does not answer. Is the demo still starting?\n")));
    response.on("close", () => forwarded.destroy());
    request.pipe(forwarded);
  });
  return new Promise((done, fail) => server.once("error", fail).listen(Number(own), hostname, () => done(server)));
}
