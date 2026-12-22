// @vitest-environment node
import * as crypto from "node:crypto";
import { readFileSync } from "node:fs";
import path from "node:path";
import vm from "node:vm";

import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * The receiver written in docs/features/outgoing-webhooks.md, run as it is written there, since readers copy it.
 * The request it is given is one that apps/api/tests/unit/test_outgoing_webhooks_guide.py shows to be signed as
 * the product signs it.
 */
const root = path.resolve(import.meta.dirname, "../../../../..");
const request = JSON.parse(
  readFileSync(path.join(root, "apps/api/tests/unit/outgoing_webhooks_signed_request.json"), "utf8"),
) as { key: string; body: string; headers: Record<string, string> };
const secret = `whsec_${Buffer.from(request.key).toString("base64")}`;
const signedAt = Number(request.headers["webhook-timestamp"]);

type Verify = (
  headers: Record<string, string>,
  body: string | Buffer,
  secret: string,
  now?: number,
) => unknown;

function receiver(): Verify {
  const guide = readFileSync(path.join(root, "docs/features/outgoing-webhooks.md"), "utf8");
  const code = /<!-- receiver: typescript -->\n```ts\n([\s\S]*?)```/.exec(guide)?.[1];
  if (!code) throw new Error("the guide no longer marks its TypeScript receiver");
  const { outputText, diagnostics } = ts.transpileModule(code, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
    reportDiagnostics: true,
  });
  expect(diagnostics).toEqual([]);
  const exports: { verify?: Verify } = {};
  // The one module the receiver needs; anything else it began to import would fail here.
  const required = (name: string) => {
    if (name !== "node:crypto") throw new Error(`the guide's receiver imports ${name}`);
    return crypto;
  };
  vm.runInNewContext(outputText, { exports, require: required, Buffer });
  if (!exports.verify) throw new Error("the guide's receiver exports no verify");
  return exports.verify;
}

describe("the guide's TypeScript receiver", () => {
  const verify = receiver();
  const event: unknown = JSON.parse(request.body);

  it("takes the request and gives the event, from text or from bytes", () => {
    expect(verify(request.headers, request.body, secret, signedAt + 60)).toEqual(event);
    expect(verify(request.headers, Buffer.from(request.body), secret, signedAt)).toEqual(event);
  });

  it("takes a signature among several, as during a rotation", () => {
    const signatures = `v1,${"A".repeat(43)}= ${request.headers["webhook-signature"]}`;
    const headers = { ...request.headers, "webhook-signature": signatures };

    expect(verify(headers, request.body, secret, signedAt)).toEqual(event);
  });

  it.each([
    ["another body", {}, `${request.body} `, secret, 0, /signature/],
    ["another secret", {}, request.body, `whsec_${Buffer.alloc(32, 1).toString("base64")}`, 0, /signature/],
    ["another id", { "webhook-id": "msg_2" }, request.body, secret, 0, /signature/],
    ["a short signature", { "webhook-signature": "v1,é" }, request.body, secret, 0, /signature/],
    ["an old request", {}, request.body, secret, 301, /long ago/],
    ["one from the future", {}, request.body, secret, -301, /long ago/],
    ["no time", { "webhook-timestamp": "soon" }, request.body, secret, 0, /not a signed request/],
    ["no signature", { "webhook-signature": "" }, request.body, secret, 0, /not a signed request/],
    ["no id", { "webhook-id": "" }, request.body, secret, 0, /not a signed request/],
  ] as const)("refuses %s", (_name, changed, body, key, secondsLater, says) => {
    expect(() => verify({ ...request.headers, ...changed }, body, key, signedAt + secondsLater)).toThrow(
      says,
    );
  });
});
