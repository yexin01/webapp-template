import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { chmodSync, mkdirSync, mkdtempSync, readdirSync, realpathSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { UnsupportedError, UsageError, compareContracts, judgeVersions, parseArguments } from "../check-contract-compat.mjs";

const repo = path.resolve(import.meta.dirname, "../..");
const script = path.join(repo, "scripts/check-contract-compat.mjs");
const hasHead = spawnSync("git", ["rev-parse", "--verify", "HEAD"], { cwd: repo, stdio: "ignore" }).status === 0;

// ---- A small contract, and the output lines that a change to it must produce -----------------------------------

const problem = (description) => ({
  description,
  content: { "application/problem+json": { schema: { $ref: "#/components/schemas/Problem" } } },
});
const json = (name) => ({
  description: "Successful Response",
  content: { "application/json": { schema: { $ref: `#/components/schemas/${name}` } } },
});

/** The document that every change below starts from. It is built anew for each call, so a test may change it. */
function baseDocument() {
  return {
    openapi: "3.1.0",
    info: { title: "Test API", version: "0.1.0" },
    paths: {
      "/api/v1/items": {
        get: {
          operationId: "list_items",
          summary: "List items",
          tags: ["items"],
          parameters: [
            { in: "query", name: "limit", required: false, schema: { type: "integer", minimum: 1, maximum: 100, default: 20 } },
            { in: "query", name: "cursor", required: false, schema: { anyOf: [{ type: "string", maxLength: 200 }, { type: "null" }] } },
          ],
          responses: {
            200: json("ItemPage"),
            429: { ...problem("Too Many Requests"), headers: { "Retry-After": { required: true, schema: { type: "integer" } } } },
          },
        },
        post: {
          operationId: "create_item",
          requestBody: { required: true, content: { "application/json": { schema: { $ref: "#/components/schemas/ItemCreate" } } } },
          responses: { 201: json("Item"), 422: problem("Validation Error") },
        },
      },
      "/api/v1/items/{item_id}": {
        delete: {
          operationId: "delete_item",
          parameters: [{ in: "path", name: "item_id", required: true, schema: { type: "string", format: "uuid" } }],
          responses: { 204: { description: "Successful Response" }, 404: problem("Not Found") },
        },
      },
    },
    components: {
      schemas: {
        ItemCreate: {
          type: "object",
          additionalProperties: false,
          required: ["name"],
          properties: {
            name: { type: "string", minLength: 1, maxLength: 120 },
            kind: { type: "string", enum: ["a", "b"] },
            size: { type: "integer", minimum: 0, maximum: 10 },
            count: { type: "integer" },
            ref: { type: "string", format: "uuid" },
            label: { anyOf: [{ type: "string" }, { type: "integer" }, { type: "null" }] },
            ids: { type: ["string", "integer"] },
            note: { type: "string" },
            tags: { type: "array", items: { type: "string", maxLength: 20 } },
          },
        },
        Item: {
          type: "object",
          required: ["id", "name", "kind", "size", "status"],
          properties: {
            id: { type: "string", format: "uuid" },
            name: { type: "string" },
            kind: { type: "string", enum: ["a", "b"] },
            size: { type: "integer" },
            ratio: { type: "number" },
            note: { anyOf: [{ type: "string" }, { type: "null" }] },
            status: { type: "string", const: "ok" },
            tags: { type: "array", items: { type: "string" } },
            owner: { type: "object", required: ["login"], properties: { login: { type: "string" } } },
          },
        },
        ItemPage: {
          type: "object",
          required: ["items", "next_cursor"],
          properties: {
            items: { type: "array", items: { $ref: "#/components/schemas/Item" } },
            next_cursor: { anyOf: [{ type: "string" }, { type: "null" }] },
          },
        },
        Problem: {
          type: "object",
          required: ["status", "detail"],
          properties: { status: { type: "integer" }, detail: { type: "string" } },
        },
      },
    },
  };
}

const route = (d) => d.paths["/api/v1/items"];
const get = (d) => route(d).get;
const post = (d) => route(d).post;
const del = (d) => d.paths["/api/v1/items/{item_id}"].delete;
const schemas = (d) => d.components.schemas;
const create = (d) => schemas(d).ItemCreate.properties;
const item = (d) => schemas(d).Item.properties;
const limit = (d) => get(d).parameters[0];
const cursor = (d) => get(d).parameters[1];
const secured = (d) => (d.components.securitySchemes = { bearer: { type: "http", scheme: "bearer" } });
/** A second scheme beside the bearer one: an API key in a header. */
const withKey = (d) => {
  secured(d);
  d.components.securitySchemes.key = { type: "apiKey", in: "header", name: "X-Api-Key" };
};
const scheme = (d, name) => d.components.securitySchemes[name];

const LIST = "GET /api/v1/items";
const CREATE = "POST /api/v1/items";
const REMOVE = "DELETE /api/v1/items/{item_id}";
const breaking = (label, where, what) => `BREAKING ${label}: ${where}: ${what}`;
const notice = (label, where, what) => `NOTICE ${label}: ${where}: ${what}`;
/** A change to a property of Item shows in two operations: the list that holds items, and the create that returns one. */
const inItem = (field, what, line = breaking) => [
  line(LIST, `response 200 $.items[]${field}`, what),
  line(CREATE, `response 201 $${field}`, what),
];

/** Compares the base document, changed by `changeBase`, with a copy of it that `changeHead` then changes. */
function compare(changeHead, changeBase) {
  const base = baseDocument();
  changeBase?.(base);
  const head = structuredClone(base);
  changeHead?.(head);
  return compareContracts(base, head);
}

const linesOf = (result) => [...result.breaking, ...result.notices];

/** Each row: what changes in the head document, the exact lines that must come out, and what changes in the base first. */
function rows(title, table) {
  for (const [name, changeHead, expected, changeBase] of table) {
    test(`${title}: ${name}`, () => {
      const result = compare(changeHead, changeBase);
      assert.deepEqual(linesOf(result), [...expected].sort());
      assert.ok(result.breaking.every((line) => line.startsWith("BREAKING ")), "a notice among the breaking changes");
      assert.ok(result.notices.every((line) => line.startsWith("NOTICE ")), "a breaking change among the notices");
    });
  }
}

test("a document compared with a copy of itself has nothing to report", () => {
  assert.deepEqual(compare(), { breaking: [], notices: [], baseVersion: "0.1.0", headVersion: "0.1.0" });
});

// ---- BREAKING: what a request no longer accepts ----------------------------------------------------------------

rows("a request is narrowed", [
  [
    "a type changes",
    (d) => (create(d).note = { type: "integer" }),
    [breaking(CREATE, "request body $.note", "type changed string -> integer")],
  ],
  [
    "a type goes from a type list",
    (d) => (create(d).ids = { type: ["string"] }),
    [breaking(CREATE, "request body $.ids", "type removed: integer")],
  ],
  [
    "a number becomes an integer",
    (d) => (create(d).count.type = "integer"),
    [breaking(CREATE, "request body $.count", "type changed number -> integer")],
    (d) => (create(d).count.type = "number"),
  ],
  [
    "an anyOf branch is removed",
    (d) => (create(d).label = { anyOf: [{ type: "string" }, { type: "null" }] }),
    [breaking(CREATE, "request body $.label", "anyOf branch removed: integer")],
  ],
  [
    "the null branch is removed, so the value is no longer nullable",
    (d) => (create(d).label = { anyOf: [{ type: "string" }, { type: "integer" }] }),
    [breaking(CREATE, "request body $.label", "no longer accepts null (the null branch was removed)")],
  ],
  [
    "an enum value is removed",
    (d) => (create(d).kind.enum = ["a"]),
    [breaking(CREATE, "request body $.kind", 'enum value removed: "b"')],
  ],
  [
    "an enum is added where there was none",
    (d) => (create(d).note = { type: "string", enum: ["x", "y"] }),
    [breaking(CREATE, "request body $.note", 'enum added: only "x", "y" accepted')],
  ],
  [
    "a const is added",
    (d) => (create(d).note = { type: "string", const: "x" }),
    [breaking(CREATE, "request body $.note", 'const added: only "x" accepted')],
  ],
  [
    "a const changes",
    (d) => (create(d).note.const = "y"),
    [breaking(CREATE, "request body $.note", 'const changed "x" -> "y"')],
    (d) => (create(d).note = { type: "string", const: "x" }),
  ],
  ["minLength is raised", (d) => (create(d).name.minLength = 5), [breaking(CREATE, "request body $.name", "minLength raised 1 -> 5")]],
  ["minLength is added", (d) => (create(d).note.minLength = 1), [breaking(CREATE, "request body $.note", "minLength added: 1")]],
  ["minimum is raised", (d) => (create(d).size.minimum = 3), [breaking(CREATE, "request body $.size", "minimum raised 0 -> 3")]],
  ["minimum is added", (d) => (create(d).count.minimum = 1), [breaking(CREATE, "request body $.count", "minimum added: 1")]],
  ["maxLength is lowered", (d) => (create(d).name.maxLength = 100), [breaking(CREATE, "request body $.name", "maxLength lowered 120 -> 100")]],
  ["maxLength is added", (d) => (create(d).note.maxLength = 10), [breaking(CREATE, "request body $.note", "maxLength added: 10")]],
  ["maximum is lowered", (d) => (create(d).size.maximum = 5), [breaking(CREATE, "request body $.size", "maximum lowered 10 -> 5")]],
  ["maximum is added", (d) => (create(d).count.maximum = 9), [breaking(CREATE, "request body $.count", "maximum added: 9")]],
  ["a format is added", (d) => (create(d).note.format = "date-time"), [breaking(CREATE, "request body $.note", "format added: date-time")]],
  [
    "a format changes",
    (d) => (create(d).ref.format = "date-time"),
    [breaking(CREATE, "request body $.ref", "format changed uuid -> date-time")],
  ],
  [
    "an optional property becomes required",
    (d) => schemas(d).ItemCreate.required.push("kind"),
    [breaking(CREATE, "request body $.kind", "property is now required")],
  ],
  [
    "a new property is required",
    (d) => {
      create(d).fresh = { type: "string" };
      schemas(d).ItemCreate.required.push("fresh");
    },
    [breaking(CREATE, "request body $.fresh", "new required property")],
  ],
  [
    "a property is removed from a closed object",
    (d) => delete create(d).note,
    [breaking(CREATE, "request body $.note", "property removed from a closed object (additionalProperties: false)")],
  ],
  [
    "an open object is closed",
    (d) => (schemas(d).ItemCreate.additionalProperties = false),
    [breaking(CREATE, "request body $", "additionalProperties closed: extra properties are no longer accepted")],
    (d) => delete schemas(d).ItemCreate.additionalProperties,
  ],
  [
    "an open object accepts values of one type only",
    (d) => (schemas(d).ItemCreate.additionalProperties = { type: "string" }),
    [breaking(CREATE, "request body $.*", "type changed any -> string")],
    (d) => delete schemas(d).ItemCreate.additionalProperties,
  ],
  [
    "the items of an array are narrowed",
    (d) => (create(d).tags.items.maxLength = 10),
    [breaking(CREATE, "request body $.tags[]", "maxLength lowered 20 -> 10")],
  ],
]);

rows("a parameter is narrowed", [
  ["a limit is lowered", (d) => (limit(d).schema.maximum = 50), [breaking(LIST, "parameter query limit", "maximum lowered 100 -> 50")]],
  [
    "a nullable parameter stops accepting null",
    (d) => (cursor(d).schema = { type: "string", maxLength: 200 }),
    [breaking(LIST, "parameter query cursor", "no longer accepts null (the null branch was removed)")],
  ],
  ["an optional parameter becomes required", (d) => (limit(d).required = true), [breaking(LIST, "parameter query limit", "made required")]],
  [
    "a required query parameter is new",
    (d) => get(d).parameters.push({ in: "query", name: "q", required: true, schema: { type: "string" } }),
    [breaking(LIST, "parameter query q", "new required parameter")],
  ],
  [
    "a required header parameter is new",
    (d) => get(d).parameters.push({ in: "header", name: "X-Tenant", required: true, schema: { type: "string" } }),
    [breaking(LIST, "parameter header X-Tenant", "new required parameter")],
  ],
  [
    "a required cookie parameter is new",
    (d) => get(d).parameters.push({ in: "cookie", name: "session", required: true, schema: { type: "string" } }),
    [breaking(LIST, "parameter cookie session", "new required parameter")],
  ],
  [
    "a path parameter is narrowed",
    (d) => (del(d).parameters[0].schema.format = "date-time"),
    [breaking(REMOVE, "parameter path item_id", "format changed uuid -> date-time")],
  ],
]);

rows("a request body or an operation goes", [
  [
    "a request body is added as required",
    (d) => (get(d).requestBody = { required: true, content: { "application/json": { schema: { type: "object" } } } }),
    [breaking(LIST, "request body", "added as required")],
  ],
  [
    "a request body becomes required",
    (d) => (post(d).requestBody.required = true),
    [breaking(CREATE, "request body", "made required")],
    (d) => (post(d).requestBody.required = false),
  ],
  [
    "a request media type is no longer accepted",
    (d) => {
      const content = post(d).requestBody.content;
      content["text/plain"] = content["application/json"];
      delete content["application/json"];
    },
    [breaking(CREATE, "request body", "media type application/json is no longer accepted")],
  ],
  [
    "the second of two request media types is no longer accepted",
    (d) => delete post(d).requestBody.content["application/x-www-form-urlencoded"],
    [breaking(CREATE, "request body", "media type application/x-www-form-urlencoded is no longer accepted")],
    (d) => (post(d).requestBody.content["application/x-www-form-urlencoded"] = { schema: { $ref: "#/components/schemas/ItemCreate" } }),
  ],
  ["an operation is removed", (d) => delete route(d).post, [breaking(CREATE, "operation", "removed")]],
  ["a whole path is removed", (d) => delete d.paths["/api/v1/items/{item_id}"], [breaking(REMOVE, "operation", "removed")]],
  [
    "an operationId changes",
    (d) => (post(d).operationId = "make_item"),
    [breaking(CREATE, "operation", 'operationId changed "create_item" -> "make_item"')],
  ],
  [
    "an operationId is removed",
    (d) => delete post(d).operationId,
    [breaking(CREATE, "operation", 'operationId removed (was "create_item")')],
  ],
]);

// ---- BREAKING: what a response no longer sends -----------------------------------------------------------------

rows("a response is widened", [
  ["a success response is removed", (d) => delete get(d).responses[200], [breaking(LIST, "response 200", "removed")]],
  [
    "a success response changes its status",
    (d) => {
      get(d).responses[202] = get(d).responses[200];
      delete get(d).responses[200];
    },
    [breaking(LIST, "response 200", "removed"), notice(LIST, "response 202", "added")],
  ],
  [
    "a media type of a success response is removed",
    (d) => {
      const content = get(d).responses[200].content;
      content["text/csv"] = content["application/json"];
      delete content["application/json"];
    },
    [breaking(LIST, "response 200", "media type application/json removed")],
  ],
  [
    "the body of a success response goes away",
    (d) => delete post(d).responses[201].content,
    [breaking(CREATE, "response 201", "body removed")],
  ],
  ["a property is removed", (d) => delete item(d).name, inItem(".name", "property removed")],
  [
    "a required property becomes optional",
    (d) => (schemas(d).Item.required = schemas(d).Item.required.filter((name) => name !== "size")),
    inItem(".size", "required property made optional"),
  ],
  [
    "a property becomes nullable",
    (d) => (item(d).name = { anyOf: [{ type: "string" }, { type: "null" }] }),
    inItem(".name", "now nullable (a null branch was added)"),
  ],
  ["a property gets another type", (d) => (item(d).size = { type: "string" }), inItem(".size", "type changed integer -> string")],
  ["an integer becomes a number", (d) => (item(d).size = { type: "number" }), inItem(".size", "type changed integer -> number")],
  ["an anyOf branch is added", (d) => item(d).note.anyOf.push({ type: "integer" }), inItem(".note", "anyOf branch added: integer")],
  ["a format is removed", (d) => delete item(d).id.format, inItem(".id", "format removed (was uuid)")],
  ["a format changes", (d) => (item(d).id.format = "date-time"), inItem(".id", "format changed uuid -> date-time")],
  ["a const is removed", (d) => delete item(d).status.const, inItem(".status", "const removed")],
  ["a const changes", (d) => (item(d).status.const = "fine"), inItem(".status", 'const changed "ok" -> "fine"')],
  ["an enum is removed", (d) => delete item(d).kind.enum, inItem(".kind", "enum removed")],
  [
    "typed extra properties become arbitrary ones",
    (d) => delete schemas(d).Item.additionalProperties,
    inItem(".*", "type changed string -> any"),
    (d) => (schemas(d).Item.additionalProperties = { type: "string" }),
  ],
  ["a nested property is removed", (d) => delete item(d).owner.properties.login, inItem(".owner.login", "property removed")],
  [
    "the items of an array change type",
    (d) => (item(d).tags.items = { type: "integer" }),
    inItem(".tags[]", "type changed string -> integer"),
  ],
  [
    "an error response is widened as well",
    (d) => (schemas(d).Problem.required = ["status"]),
    [
      breaking(LIST, "response 429 $.detail", "required property made optional"),
      breaking(CREATE, "response 422 $.detail", "required property made optional"),
      breaking(REMOVE, "response 404 $.detail", "required property made optional"),
    ],
  ],
  [
    "a required header is removed",
    (d) => delete get(d).responses[429].headers["Retry-After"],
    [breaking(LIST, "response 429 header Retry-After", "required header removed")],
  ],
  [
    "a required header becomes optional",
    (d) => delete get(d).responses[429].headers["Retry-After"].required,
    [breaking(LIST, "response 429 header Retry-After", "required header made optional")],
  ],
  [
    "a header changes type",
    (d) => (get(d).responses[429].headers["Retry-After"].schema = { type: "string" }),
    [breaking(LIST, "response 429 header Retry-After", "type changed integer -> string")],
  ],
]);

// The limits pydantic writes for a list's length, gt/lt and a pattern: a request may not tighten them, and a response
// that loosens them is a notice.
rows("list, strict-bound and pattern limits", [
  ["a request list gets a least and a most", (d) => Object.assign(create(d).tags, { minItems: 1, maxItems: 5 }), [breaking(CREATE, "request body $.tags", "minItems added: 1"), breaking(CREATE, "request body $.tags", "maxItems added: 5")]],
  ["a request number gets a strict bound", (d) => (create(d).size.exclusiveMinimum = 0), [breaking(CREATE, "request body $.size", "exclusiveMinimum added: 0")]],
  ["a request string gets a pattern", (d) => (create(d).name.pattern = "^a"), [breaking(CREATE, "request body $.name", "pattern added: ^a")]],
  ["a request pattern changes", (d) => (create(d).name.pattern = "^b"), [breaking(CREATE, "request body $.name", "pattern changed ^a -> ^b")], (d) => (create(d).name.pattern = "^a")],
  ["a request list may get longer", (d) => (create(d).tags.maxItems = 9), [], (d) => (create(d).tags.maxItems = 5)],
  ["a request strict bound is lowered", (d) => (create(d).size.exclusiveMaximum = 5), [breaking(CREATE, "request body $.size", "exclusiveMaximum lowered 9 -> 5")], (d) => (create(d).size.exclusiveMaximum = 9)],
]);

// ---- BREAKING and NOTICE: security -----------------------------------------------------------------------------

const REQUIRES_AUTH = "added: the operation now requires authentication";

rows("security", [
  [
    "added to an operation when the base declares schemes",
    (d) => (get(d).security = [{ bearer: [] }]),
    [breaking(LIST, "security", REQUIRES_AUTH)],
    secured,
  ],
  [
    "added to an operation that had security: [] when the base declares schemes",
    (d) => (get(d).security = [{ bearer: [] }]),
    [breaking(LIST, "security", REQUIRES_AUTH)],
    (d) => {
      secured(d);
      get(d).security = [];
    },
  ],
  [
    "added at the top of the document, which every operation without security of its own inherits",
    (d) => (d.security = [{ bearer: [] }]),
    [breaking(LIST, "security", REQUIRES_AUTH), breaking(CREATE, "security", REQUIRES_AUTH), breaking(REMOVE, "security", REQUIRES_AUTH)],
    secured,
  ],
  [
    "added at the top of the document, except where an operation says security: []",
    (d) => (d.security = [{ bearer: [] }]),
    [breaking(CREATE, "security", REQUIRES_AUTH), breaking(REMOVE, "security", REQUIRES_AUTH)],
    (d) => {
      secured(d);
      get(d).security = [];
    },
  ],
  [
    "added with its scheme when the base declares no schemes at all: it documents what the API already did",
    (d) => {
      secured(d);
      get(d).security = [{ bearer: [] }];
    },
    [
      notice(LIST, "security", "added (the base declares no security schemes, so this documents what the API already did)"),
      "NOTICE components.securitySchemes.bearer: added",
    ],
  ],
  [
    "an alternative without requirements means no security",
    (d) => (get(d).security = [{}, { bearer: [] }]),
    [],
    secured,
  ],
  [
    "removed: no client breaks, and the run says it",
    (d) => delete get(d).security,
    [notice(LIST, "security", "removed: the operation no longer requires authentication")],
    (d) => {
      secured(d);
      get(d).security = [{ bearer: [] }];
    },
  ],
  [
    "another scheme in place of the one a client sends",
    (d) => (get(d).security = [{ key: [] }]),
    [breaking(LIST, "security", "requirement changed: bearer is no longer enough")],
    (d) => {
      withKey(d);
      get(d).security = [{ bearer: [] }];
    },
  ],
  [
    "an alternative is added, so every client still gets in",
    (d) => (get(d).security = [{ bearer: [] }, { key: [] }]),
    [notice(LIST, "security", "requirement changed")],
    (d) => {
      withKey(d);
      get(d).security = [{ bearer: [] }];
    },
  ],
  [
    "an alternative is removed",
    (d) => (get(d).security = [{ bearer: [] }]),
    [breaking(LIST, "security", "requirement changed: key is no longer enough")],
    (d) => {
      withKey(d);
      get(d).security = [{ bearer: [] }, { key: [] }];
    },
  ],
  [
    "a second scheme is required with the first",
    (d) => (get(d).security = [{ bearer: [], key: [] }]),
    [breaking(LIST, "security", "requirement changed: bearer is no longer enough")],
    (d) => {
      withKey(d);
      get(d).security = [{ bearer: [] }];
    },
  ],
  [
    "one of two schemes required together is no longer required",
    (d) => (get(d).security = [{ key: [] }]),
    [notice(LIST, "security", "requirement changed")],
    (d) => {
      withKey(d);
      get(d).security = [{ bearer: [], key: [] }];
    },
  ],
  [
    "a scope is required",
    (d) => (get(d).security = [{ bearer: ["read", "write"] }]),
    [breaking(LIST, "security", "requirement changed: bearer (read) is no longer enough")],
    (d) => {
      secured(d);
      get(d).security = [{ bearer: ["read"] }];
    },
  ],
  [
    "a scope is no longer required",
    (d) => (get(d).security = [{ bearer: ["read"] }]),
    [notice(LIST, "security", "requirement changed")],
    (d) => {
      secured(d);
      get(d).security = [{ bearer: ["read", "write"] }];
    },
  ],
]);

const BEARER = "components.securitySchemes.bearer";
const KEY = "components.securitySchemes.key";
const OIDC = "https://login.example/.well-known/openid-configuration";
const OIDC_V2 = "https://login.example/v2/.well-known/openid-configuration";

rows("security schemes, which clients are configured for", [
  ["a scheme is removed", (d) => delete d.components.securitySchemes.bearer, [`BREAKING ${BEARER}: removed`], secured],
  ["its HTTP scheme changes", (d) => (scheme(d, "bearer").scheme = "basic"), [`BREAKING ${BEARER}: scheme changed "bearer" -> "basic"`], secured],
  [
    "its type changes, which is the one change reported",
    (d) => (d.components.securitySchemes.bearer = { type: "apiKey", in: "query", name: "token" }),
    [`BREAKING ${BEARER}: type changed "http" -> "apiKey"`],
    (d) => {
      secured(d);
      scheme(d, "bearer").bearerFormat = "JWT";
    },
  ],
  ["an API key moves", (d) => (scheme(d, "key").in = "query"), [`BREAKING ${KEY}: in changed "header" -> "query"`], withKey],
  ["an API key is renamed", (d) => (scheme(d, "key").name = "X-Key"), [`BREAKING ${KEY}: name changed "X-Api-Key" -> "X-Key"`], withKey],
  [
    "an API key moves out of a header, where the case of its name stops being ignored",
    (d) => Object.assign(scheme(d, "key"), { in: "query", name: "x-api-key" }),
    [`BREAKING ${KEY}: in changed "header" -> "query"`, `BREAKING ${KEY}: name changed "X-Api-Key" -> "x-api-key"`],
    withKey,
  ],
  [
    "the OpenID Connect URL changes",
    (d) => (scheme(d, "oidc").openIdConnectUrl = OIDC_V2),
    [`BREAKING components.securitySchemes.oidc: openIdConnectUrl changed "${OIDC}" -> "${OIDC_V2}"`],
    (d) => (d.components.securitySchemes = { oidc: { type: "openIdConnect", openIdConnectUrl: OIDC } }),
  ],
  ["a bearerFormat is added", (d) => (scheme(d, "bearer").bearerFormat = "JWT"), [`NOTICE ${BEARER}: bearerFormat added: "JWT"`], secured],
  [
    "a bearerFormat changes",
    (d) => (scheme(d, "bearer").bearerFormat = "opaque"),
    [`NOTICE ${BEARER}: bearerFormat changed "JWT" -> "opaque"`],
    (d) => {
      secured(d);
      scheme(d, "bearer").bearerFormat = "JWT";
    },
  ],
  ["a scheme is added", (d) => (d.components.securitySchemes.mtls = { type: "mutualTLS" }), ["NOTICE components.securitySchemes.mtls: added"], secured],
]);

// ---- NOTICE ----------------------------------------------------------------------------------------------------

rows("worth a notice", [
  [
    "a new operation",
    (d) => (d.paths["/api/v1/items/{item_id}"].get = { operationId: "read_item", responses: { 200: json("Item") } }),
    [notice("GET /api/v1/items/{item_id}", "operation", "added")],
  ],
  ["an error status is added", (d) => (post(d).responses[409] = problem("Conflict")), [notice(CREATE, "response 409", "added")]],
  ["an error status is removed", (d) => delete get(d).responses[429], [notice(LIST, "response 429", "removed")]],
  ["an enum value is added in a response", (d) => item(d).kind.enum.push("c"), inItem(".kind", 'enum value added: "c"', notice)],
  ["a parameter is removed", (d) => get(d).parameters.pop(), [notice(LIST, "parameter query cursor", "removed")]],
  [
    "a path parameter is renamed: the operation is the same one",
    (d) => {
      const operation = del(d);
      operation.parameters[0].name = "id";
      d.paths["/api/v1/items/{id}"] = { delete: operation };
      delete d.paths["/api/v1/items/{item_id}"];
    },
    [notice("DELETE /api/v1/items/{id}", "parameter path id", "renamed from item_id")],
  ],
  ["a default changes", (d) => (limit(d).schema.default = 50), [notice(LIST, "parameter query limit", "default changed 20 -> 50")]],
  ["a default is added", (d) => (cursor(d).schema.default = null), [notice(LIST, "parameter query cursor", "default added: null")]],
  ["a default is removed", (d) => delete limit(d).schema.default, [notice(LIST, "parameter query limit", "default removed (was 20)")]],
  [
    "a response header is added",
    (d) => (get(d).responses[200].headers = { "X-Request-Id": { schema: { type: "string" } } }),
    [notice(LIST, "response 200 header X-Request-Id", "added")],
  ],
  [
    "an optional response header is removed",
    (d) => delete get(d).responses[429].headers["Retry-After"],
    [notice(LIST, "response 429 header Retry-After", "optional header removed")],
    (d) => delete get(d).responses[429].headers["Retry-After"].required,
  ],
  ["an error response loses its body", (d) => delete get(d).responses[429].content, [notice(LIST, "response 429", "body removed")]],
  ["a request body is removed", (d) => delete post(d).requestBody, [notice(CREATE, "request body", "removed")]],
  [
    "a response limit is widened or dropped: only a client that validates what it receives notices",
    (d) => {
      item(d).name.maxLength = 200;
      item(d).name.minLength = 0;
      delete item(d).size.maximum;
      item(d).ratio.minimum = -1;
    },
    [
      ...inItem(".name", "maxLength raised 120 -> 200", notice),
      ...inItem(".name", "minLength lowered 1 -> 0", notice),
      ...inItem(".size", "maximum removed (was 10)", notice),
      ...inItem(".ratio", "minimum lowered 0 -> -1", notice),
    ],
    (d) => {
      Object.assign(item(d).name, { minLength: 1, maxLength: 120 });
      item(d).size.maximum = 10;
      item(d).ratio.minimum = 0;
    },
  ],
  ["servers are declared", (d) => (d.servers = [{ url: "/" }]), ['NOTICE servers: changed [] -> [{"url":"/"}]']],
  [
    "the servers change",
    (d) => (d.servers[0].url = "/v1"),
    ['NOTICE servers: changed [{"url":"/"}] -> [{"url":"/v1"}]'],
    (d) => (d.servers = [{ url: "/" }]),
  ],
]);

// ---- Nothing ---------------------------------------------------------------------------------------------------

/** Two objects of different shapes, which only the properties they require tell apart. */
const twoShapes = () => [
  { type: "object", required: ["login"], properties: { login: { type: "string" } } },
  { type: "object", required: ["id"], properties: { id: { type: "integer" } } },
];

rows("not a finding", [
  [
    "descriptions, summaries, tags, titles, examples and deprecated flags",
    (d) => {
      get(d).summary = "Another summary";
      get(d).description = "Now it has a description";
      get(d).tags = ["other"];
      get(d).deprecated = true;
      get(d).responses[200].description = "Everything is fine";
      schemas(d).Item.title = "An item";
      schemas(d).Item.description = "What an item is";
      item(d).name.examples = ["x"];
      item(d).name.example = "x";
      create(d).note.title = "Note";
      limit(d).description = "How many";
      limit(d).example = 5;
      d.info.title = "Another title";
      d.tags = [{ name: "items" }];
    },
    [],
  ],
  [
    "the case of an HTTP scheme or of an API key's header, and a scheme's description",
    (d) => {
      scheme(d, "bearer").scheme = "Bearer";
      scheme(d, "bearer").description = "A session token";
      scheme(d, "key").name = "x-api-key";
    },
    [],
    withKey,
  ],
  ["a vendor extension on an operation", (d) => (get(d)["x-internal"] = true), []],
  ["a new optional request property", (d) => (create(d).fresh = { type: "string" }), []],
  ["a new response property", (d) => (item(d).fresh = { type: "string" }), []],
  ["a request maxLength is widened", (d) => (create(d).name.maxLength = 200), []],
  ["a request minLength is lowered", (d) => (create(d).name.minLength = 0), []],
  [
    "a request minimum is lowered and a maximum raised",
    (d) => {
      create(d).size.minimum = -5;
      create(d).size.maximum = 50;
    },
    [],
  ],
  [
    "a request limit is dropped",
    (d) => {
      delete create(d).name.maxLength;
      delete create(d).size.minimum;
    },
    [],
  ],
  ["a request format is dropped", (d) => delete create(d).ref.format, []],
  ["a response format is added", (d) => (item(d).name.format = "uuid"), []],
  [
    "a response limit is added or tightened",
    (d) => {
      item(d).name.maxLength = 100;
      item(d).size.maximum = 5;
      item(d).ratio.minimum = 1;
    },
    [],
    (d) => {
      item(d).name.maxLength = 120;
      item(d).size.maximum = 10;
    },
  ],
  [
    "a nullable formatted value, a type list in the base and anyOf in the head",
    (d) => {
      create(d).ref = { anyOf: [{ type: "string", format: "uuid" }, { type: "null" }] };
      item(d).id = { anyOf: [{ type: "string", format: "uuid" }, { type: "null" }] };
    },
    [],
    (d) => {
      create(d).ref = { type: ["string", "null"], format: "uuid" };
      item(d).id = { type: ["string", "null"], format: "uuid" };
    },
  ],
  [
    "a nullable formatted value, anyOf in the base and a type list in the head",
    (d) => {
      create(d).ref = { type: ["string", "null"], format: "uuid" };
      item(d).id = { type: ["string", "null"], format: "uuid" };
    },
    [],
    (d) => {
      create(d).ref = { anyOf: [{ type: "string", format: "uuid" }, { type: "null" }] };
      item(d).id = { anyOf: [{ type: "string", format: "uuid" }, { type: "null" }] };
    },
  ],
  ["a response enum is narrowed", (d) => (item(d).kind.enum = ["a"]), []],
  ["a request enum gains a value", (d) => create(d).kind.enum.push("c"), []],
  ["a request enum is dropped", (d) => delete create(d).kind.enum, []],
  [
    "a request const becomes an enum that includes it",
    (d) => (create(d).note = { type: "string", enum: ["x", "y"] }),
    [],
    (d) => (create(d).note = { type: "string", const: "x" }),
  ],
  ["an integer becomes a number in a request", (d) => (create(d).size.type = "number"), []],
  ["a request becomes nullable", (d) => (create(d).note = { anyOf: [{ type: "string" }, { type: "null" }] }), []],
  ["a request gains an anyOf branch", (d) => create(d).label.anyOf.push({ type: "boolean" }), []],
  ["a request property is no longer required", (d) => (schemas(d).ItemCreate.required = []), []],
  ["a closed request object is opened", (d) => delete schemas(d).ItemCreate.additionalProperties, []],
  [
    "a request object drops a property while it stays open",
    (d) => delete create(d).note,
    [],
    (d) => delete schemas(d).ItemCreate.additionalProperties,
  ],
  ["an optional response property becomes required", (d) => schemas(d).Item.required.push("note"), []],
  ["a nullable response property is no longer nullable", (d) => (item(d).note = { type: "string" }), []],
  ["a number becomes an integer in a response", (d) => (item(d).ratio = { type: "integer" }), []],
  ["the extra properties of a response get a type", (d) => (schemas(d).Item.additionalProperties = { type: "string" }), []],
  ["a response const becomes an enum of that value", (d) => (item(d).status = { type: "string", enum: ["ok"] }), []],
  ["a response gains a media type", (d) => (get(d).responses[200].content["text/csv"] = { schema: { type: "string" } }), []],
  [
    "an optional request body is added",
    (d) => (get(d).requestBody = { content: { "application/json": { schema: { type: "object" } } } }),
    [],
  ],
  ["an optional query parameter is added", (d) => get(d).parameters.push({ in: "query", name: "q", schema: { type: "string" } }), []],
  [
    "a header parameter is matched whatever the case of its name",
    (d) => (get(d).parameters[2].name = "x-tenant"),
    [],
    (d) => get(d).parameters.push({ in: "header", name: "X-Tenant", required: true, schema: { type: "string" } }),
  ],
  [
    "the order of enum values and anyOf branches",
    (d) => {
      item(d).kind.enum.reverse();
      create(d).label.anyOf.reverse();
    },
    [],
  ],
  // Two branches of one type: each value is compared with the branch it differs from least, not with the first.
  ["the order of anyOf branches of one type, in a request", (d) => create(d).label.anyOf.reverse(), [], (d) => (create(d).label = { anyOf: twoShapes() })],
  ["the order of anyOf branches of one type, in a response", (d) => item(d).owner.anyOf.reverse(), [], (d) => (item(d).owner = { anyOf: twoShapes() })],
  [
    "a component schema is renamed, and its references with it",
    (d) => {
      schemas(d).ItemV2 = schemas(d).Item;
      delete schemas(d).Item;
      post(d).responses[201].content["application/json"].schema.$ref = "#/components/schemas/ItemV2";
      schemas(d).ItemPage.properties.items.items.$ref = "#/components/schemas/ItemV2";
    },
    [],
  ],
  [
    "a reference is replaced by the schema it points at",
    (d) => (post(d).responses[201].content["application/json"].schema = structuredClone(schemas(d).Item)),
    [],
  ],
  [
    "a type list and the anyOf with the same meaning",
    (d) => (item(d).name = { anyOf: [{ type: "string", enum: ["a"] }, { type: "null" }] }),
    [],
    (d) => (item(d).name = { type: ["string", "null"], enum: ["a", null] }),
  ],
]);

test("findings are sorted and listed once", () => {
  // Both alternatives of the base are strings that the head no longer takes, which gives the same line twice.
  const twice = compare(
    (d) => (create(d).label = { type: "boolean" }),
    (d) => (create(d).label = { anyOf: [{ type: "string", maxLength: 5 }, { type: "string", format: "uuid" }] }),
  );
  assert.deepEqual(twice.breaking, [breaking(CREATE, "request body $.label", "anyOf branch removed: string")]);

  const several = compare((d) => {
    delete route(d).post;
    delete d.paths["/api/v1/items/{item_id}"];
    get(d).responses[409] = problem("Conflict");
    delete get(d).responses[429];
  });
  assert.equal(several.breaking.length, 2);
  assert.equal(several.notices.length, 2);
  assert.deepEqual(linesOf(several), [...linesOf(several)].sort());
});

test("an operation is matched by method and path, so the same path with another method is another operation", () => {
  const result = compare((d) => {
    delete route(d).get;
    route(d).put = { operationId: "replace_items", responses: { 200: json("ItemPage") } };
  });
  assert.deepEqual(linesOf(result), [breaking(LIST, "operation", "removed"), notice("PUT /api/v1/items", "operation", "added")].sort());
});

// ---- Stopping instead of guessing ------------------------------------------------------------------------------

const unsupported = [
  ["a schema keyword `patternProperties`", (d) => (item(d).owner.patternProperties = {}), /schema keyword "patternProperties" is not understood/],
  ["a schema keyword `oneOf`", (d) => (item(d).note = { oneOf: [{ type: "string" }, { type: "null" }] }), /schema keyword "oneOf" is not understood/],
  ["a schema keyword `allOf`", (d) => (item(d).owner = { allOf: [{ type: "object" }] }), /schema keyword "allOf" is not understood/],
  ["a schema keyword `not`", (d) => (item(d).owner = { not: { type: "string" } }), /schema keyword "not" is not understood/],
  ["a schema keyword `uniqueItems`", (d) => (create(d).tags.uniqueItems = true), /schema keyword "uniqueItems" is not understood/],
  ["a schema keyword `multipleOf`", (d) => (create(d).size.multipleOf = 2), /schema keyword "multipleOf" is not understood/],
  ["a pattern that is not text", (d) => (create(d).name.pattern = 1), /schema keyword "pattern" is not a string/],
  ["the OpenAPI 3.0 keyword `nullable`", (d) => (create(d).note.nullable = true), /schema keyword "nullable" is not understood/],
  ["a schema keyword `discriminator`", (d) => (item(d).owner.discriminator = { propertyName: "kind" }), /schema keyword "discriminator" is not understood/],
  ["a type that JSON Schema does not have", (d) => (create(d).note.type = "text"), /schema type "text" is not understood/],
  ["a limit that is not a number", (d) => (create(d).name.maxLength = "120"), /schema keyword "maxLength" is not a number/],
  ["an `anyOf` with a `type` beside it", (d) => (create(d).label.type = "string"), /schema keyword "type" next to anyOf is not understood/],
  [
    "a validation keyword beside a `$ref`",
    (d) => (item(d).owner = { $ref: "#/components/schemas/Problem", maxLength: 3 }),
    /schema keyword "maxLength" next to \$ref is not understood/,
  ],
  ["a `$ref` outside the document", (d) => (item(d).owner = { $ref: "other.json#/Owner" }), /\$ref "other\.json#\/Owner" is not a local reference/],
  [
    "a `$ref` that points nowhere",
    (d) => (item(d).owner = { $ref: "#/components/schemas/Missing" }),
    /\$ref "#\/components\/schemas\/Missing" does not resolve/,
  ],
  [
    "`$ref`s that lead back to each other",
    (d) => {
      schemas(d).A = { $ref: "#/components/schemas/B" };
      schemas(d).B = { $ref: "#/components/schemas/A" };
    },
    /leads back to itself/,
  ],
  ["an operation key", (d) => (get(d).callbacks = {}), /GET \/api\/v1\/items: operation key "callbacks" is not understood/],
  ["a parameter key", (d) => (limit(d).style = "form"), /parameter key "style" is not understood/],
  ["a request body key", (d) => (post(d).requestBody.$ref = "#/x"), /requestBody key "\$ref" is not understood/],
  ["a response key", (d) => (get(d).responses[200].links = {}), /response key "links" is not understood/],
  ["a header key", (d) => (get(d).responses[429].headers["Retry-After"].style = "simple"), /header key "style" is not understood/],
  ["a media type key", (d) => (post(d).requestBody.content["application/json"].encoding = {}), /media type key "encoding" is not understood/],
  ["a path item key", (d) => (route(d).parameters = []), /path item key "parameters" is not understood/],
  ["a top-level key", (d) => (d.webhooks = {}), /top-level key "webhooks" is not understood/],
  ["a components key", (d) => (d.components.parameters = {}), /components key "parameters" is not understood/],
  ["an OpenAPI version other than 3.1", (d) => (d.openapi = "3.0.3"), /openapi "3\.0\.3" is not understood/],
  [
    "two paths that differ only in the names of their parameters",
    (d) => (d.paths["/api/v1/items/{id}"] = { delete: structuredClone(del(d)) }),
    /differ only in parameter names/,
  ],
  ["a response status that is not one", (d) => (get(d).responses.ok = { description: "x" }), /response status "ok" is not understood/],
  [
    "a security scheme of type oauth2, whose flows have no rule",
    (d) => {
      secured(d);
      d.components.securitySchemes.oauth = { type: "oauth2", flows: {} };
    },
    /components\.securitySchemes\.oauth: security scheme type "oauth2" is not understood/,
  ],
  [
    "a security scheme key",
    (d) => {
      secured(d);
      scheme(d, "bearer").$ref = "#/x";
    },
    /components\.securitySchemes\.bearer: security scheme key "\$ref" is not understood/,
  ],
  [
    "a security scheme field that is not a string",
    (d) => {
      secured(d);
      scheme(d, "bearer").scheme = 1;
    },
    /security scheme key "scheme" is not a string/,
  ],
  [
    "a security requirement that names a scheme the document does not define",
    (d) => {
      secured(d);
      get(d).security = [{ bearerAuth: [] }];
    },
    /GET \/api\/v1\/items: security requirement names "bearerAuth", which components\.securitySchemes does not define/,
  ],
  [
    "a document-wide security requirement without any scheme defined",
    (d) => (d.security = [{ bearer: [] }]),
    /\$: security requirement names "bearer", which components\.securitySchemes does not define/,
  ],
  [
    "scopes that are not a list of names",
    (d) => {
      secured(d);
      get(d).security = [{ bearer: "read" }];
    },
    /the scopes of security requirement "bearer" are not a list of names/,
  ],
];

for (const [name, change, pattern] of unsupported) {
  test(`stops on ${name}, in either document, with the place and what to do`, () => {
    // In the head only.
    assert.throws(
      () => compare(change),
      (error) =>
        error instanceof UnsupportedError &&
        pattern.test(error.message) &&
        /^head document: /m.test(error.message) &&
        !/base document/.test(error.message) &&
        error.message.endsWith("\nTeach scripts/check-contract-compat.mjs before trusting a pass."),
    );
    // In both: the document that was committed earlier could not be read either.
    assert.throws(
      () => compare(undefined, change),
      (error) => error instanceof UnsupportedError && /^base document: /m.test(error.message) && /^head document: /m.test(error.message),
    );
  });
}

test("every keyword that is not understood is named once, with the first place it appears", () => {
  let error;
  assert.throws(
    () =>
      compare((d) => {
        create(d).name.multipleOf = 2;
        create(d).note.multipleOf = 3;
        item(d).name.contentMediaType = "text/plain";
      }),
    (caught) => ((error = caught), caught instanceof UnsupportedError),
  );
  assert.deepEqual(error.message.split("\n"), [
    'head document: GET /api/v1/items: response 200 $.items[].name: schema keyword "contentMediaType" is not understood',
    'head document: POST /api/v1/items: request body $.name: schema keyword "multipleOf" is not understood',
    "Teach scripts/check-contract-compat.mjs before trusting a pass.",
  ]);
});

test("a document that is not an object is refused", () => {
  assert.throws(() => compareContracts([], baseDocument()), /base document: \$: the document is not an object/);
});

// ---- The version rule, in process ------------------------------------------------------------------------------

test("judgeVersions: the leading non-zero component, and the lowest version that raises it", () => {
  /** [base, head, whether the head acknowledges a breaking change, the lowest head version that would] */
  const table = [
    ["0.1.0", "0.2.0", true, "0.2.0"],
    ["0.1.0", "0.1.9", false, "0.2.0"],
    ["0.1.9", "1.0.0", true, "0.2.0"],
    ["1.4.0", "2.0.0", true, "2.0.0"],
    ["1.4.7", "1.9.9", false, "2.0.0"],
    ["0.0.3", "0.0.4", true, "0.0.4"],
    ["0.0.3", "0.0.3", false, "0.0.4"],
    ["0.0.3", "0.1.0", true, "0.0.4"],
    ["0.0.0", "0.0.1", true, "0.0.1"],
    ["0.0.0", "0.0.0", false, "0.0.1"],
    ["0.9.9", "0.10.0", true, "0.10.0"],
    ["99999999999999999999.0.0", "100000000000000000000.0.0", true, "100000000000000000000.0.0"],
  ];
  for (const [base, head, acknowledged, required] of table) {
    assert.deepEqual(judgeVersions(base, head), { acknowledged, required }, `${base} -> ${head}`);
  }
  for (const [base, head] of [["0.2.0", "0.1.0"], ["1.0.0", "0.9.9"], ["10.0.0", "9.0.0"], ["0.0.2", "0.0.1"]]) {
    assert.equal(judgeVersions(base, head).error, `info.version went down (${base} -> ${head})`);
  }
});

test("judgeVersions: only MAJOR.MINOR.PATCH with digits is a version", () => {
  for (const bad of ["", "1", "0.1", "1.2.3.4", "v1.2.3", "1.2.3-rc.1", "1.2.3+build", " 1.2.3", "1.2.3\n", "1.2.x", "-1.2.3", "\u0661.2.3", 1, null]) {
    assert.match(judgeVersions("0.1.0", bad).error, /^the head info\.version .* is not MAJOR\.MINOR\.PATCH \(digits only\)$/, JSON.stringify(bad));
    assert.match(judgeVersions(bad, "0.1.0").error, /^the base info\.version .* is not MAJOR\.MINOR\.PATCH \(digits only\)$/, JSON.stringify(bad));
  }
  assert.equal(judgeVersions("0.1.0", undefined).error, "the head document has no info.version");
  assert.equal(judgeVersions(undefined, "0.1.0").error, "the base document has no info.version");
});

test("parseArguments reads the options, and refuses an unknown one, a stray argument, or a missing value", () => {
  assert.deepEqual(parseArguments([]), { requireBase: false });
  assert.deepEqual(parseArguments(["--base", "origin/main", "--base-file", "a.json", "--head-file", "b.json", "--require-base"]), {
    requireBase: true,
    base: "origin/main",
    baseFile: "a.json",
    headFile: "b.json",
  });
  const refused = [
    ["--bogus"],
    ["HEAD"],
    ["--base"],
    ["--base-file"],
    ["--head-file"],
    ["--base", "--require-base"],
    ["--base", ""],
    ["--base-file", "-x"],
    ["--require-base=1"],
    ["--base", "main", "--bogus"],
  ];
  for (const args of refused) assert.throws(() => parseArguments(args), UsageError, args.join(" "));
  assert.throws(() => parseArguments(["--base"]), /--base needs a value/);
  assert.throws(() => parseArguments(["--bogus"]), /unknown option or argument --bogus/);
});

// ---- Running the script ----------------------------------------------------------------------------------------

const SCRATCH = realpathSync.native(tmpdir());

function scratch(t) {
  const dir = mkdtempSync(path.join(SCRATCH, "contract-compat-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  return dir;
}

function write(dir, name, document) {
  const file = path.join(dir, name);
  writeFileSync(file, typeof document === "string" ? document : JSON.stringify(document, null, 2));
  return file;
}

/** Runs the script like CI would. CONTRACT_BASE is the caller's to set, so it is cleared unless the test sets it. */
function cli(args, env = {}, options = {}) {
  const environment = { ...process.env };
  delete environment.CONTRACT_BASE;
  const run = spawnSync(process.execPath, [options.script ?? script, ...args], {
    encoding: "utf8",
    env: { ...environment, ...env },
    cwd: options.cwd,
    timeout: 30_000, // A loop in the comparison must fail the test, not stop the run.
  });
  assert.equal(run.error, undefined, `the script did not finish: ${run.error}`);
  return { status: run.status, stdout: run.stdout, stderr: run.stderr, output: run.stdout + run.stderr };
}

const lastLine = (run) => run.output.trim().split("\n").at(-1);

/** The script on two documents in files. The summary line comes back with the path of the base file as BASE. */
function check(t, base, head, extra = []) {
  const dir = scratch(t);
  const baseFile = write(dir, "base.json", base);
  const headFile = write(dir, "head.json", head);
  const run = cli(["--base-file", baseFile, "--head-file", headFile, ...extra]);
  return { ...run, baseFile, headFile, summary: lastLine(run).replaceAll(baseFile, "BASE") };
}

const withVersion = (version, { removesAnOperation = false } = {}) => {
  const document = baseDocument();
  if (version === undefined) delete document.info.version;
  else document.info.version = version;
  if (removesAnOperation) delete route(document).post;
  return document;
};

const REMOVED = breaking(CREATE, "operation", "removed");
const ACKNOWLEDGED = (from, to) => `OK against file BASE: 1 breaking change, acknowledged by the version bump (info.version ${from} -> ${to}).`;
const NO_BUMP = (from, to, needed) =>
  `FAIL against file BASE: 1 breaking change and no version bump (info.version ${from} -> ${to}). ` +
  `Raise info.version's leading non-zero component (${from} -> ${needed}), or keep the old contract.`;

/** [base version, head version, whether the head removes an operation, exit status, the summary line] */
const versionCases = [
  ["0.1.0", "0.2.0", true, 0, ACKNOWLEDGED("0.1.0", "0.2.0")],
  ["0.1.0", "1.0.0", true, 0, ACKNOWLEDGED("0.1.0", "1.0.0")],
  ["0.1.0", "0.1.5", true, 1, NO_BUMP("0.1.0", "0.1.5", "0.2.0")],
  ["1.4.0", "2.0.0", true, 0, ACKNOWLEDGED("1.4.0", "2.0.0")],
  ["1.4.0", "1.5.0", true, 1, NO_BUMP("1.4.0", "1.5.0", "2.0.0")],
  ["0.0.3", "0.0.4", true, 0, ACKNOWLEDGED("0.0.3", "0.0.4")],
  ["0.1.0", "0.1.5", false, 0, "OK against file BASE: no breaking change (info.version 0.1.0 -> 0.1.5)."],
  ["0.2.0", "0.1.0", false, 1, "FAIL against file BASE: info.version went down (0.2.0 -> 0.1.0)."],
  ["1.0.0", "0.9.0", true, 1, "FAIL against file BASE: info.version went down (1.0.0 -> 0.9.0)."],
  ["0.1.0", "0.1", false, 1, 'FAIL against file BASE: the head info.version "0.1" is not MAJOR.MINOR.PATCH (digits only).'],
  ["0.1.0", undefined, false, 1, "FAIL against file BASE: the head document has no info.version."],
  ["0.1", "0.1.0", false, 1, 'FAIL against file BASE: the base info.version "0.1" is not MAJOR.MINOR.PATCH (digits only).'],
];

for (const [from, to, removes, status, summary] of versionCases) {
  const change = removes ? "an operation removed" : "no breaking change";
  test(`version ${from} -> ${to ?? "(none)"} with ${change}: exit ${status}`, (t) => {
    const run = check(t, withVersion(from), withVersion(to, { removesAnOperation: removes }));
    assert.equal(run.status, status, run.output);
    assert.equal(run.summary, summary);
    assert.equal(status === 0 ? run.stderr : run.stdout, "", "a passing run prints on stdout, a failing one on stderr");
    // The findings are listed whatever the verdict, an acknowledged one too.
    assert.equal(run.output.split("\n").includes(REMOVED), removes, run.output);
  });
}

// ---- Stopping, through the command line ------------------------------------------------------------------------

/** [what is not understood, how the head document uses it, the exact first line printed] */
const stops = [
  [
    "a schema keyword (multipleOf)",
    (d) => (create(d).name.multipleOf = 2),
    'head document: POST /api/v1/items: request body $.name: schema keyword "multipleOf" is not understood',
  ],
  [
    "a schema keyword (oneOf)",
    (d) => (item(d).note = { oneOf: [{ type: "string" }, { type: "null" }] }),
    'head document: GET /api/v1/items: response 200 $.items[].note: schema keyword "oneOf" is not understood',
  ],
  [
    "an operation key",
    (d) => (get(d).callbacks = {}),
    'head document: GET /api/v1/items: operation key "callbacks" is not understood',
  ],
];

for (const [name, change, first] of stops) {
  test(`${name} that is not understood stops the run with exit 1, naming it and where, even with a version bump`, (t) => {
    const head = withVersion("0.2.0");
    change(head);
    const run = check(t, withVersion("0.1.0"), head);
    assert.equal(run.status, 1, run.output);
    assert.equal(run.stdout, "");
    assert.equal(run.stderr, `${first}\nTeach scripts/check-contract-compat.mjs before trusting a pass.\n`);
  });
}

// ---- Recursive schemas, through the command line, because a loop must not hang the test run --------------------

const treeDocument = ({ name = "Tree", change } = {}) => {
  const ref = { $ref: `#/components/schemas/${name}` };
  const document = {
    openapi: "3.1.0",
    info: { title: "Trees", version: "0.1.0" },
    paths: {
      "/trees": {
        post: {
          operationId: "create_tree",
          requestBody: { required: true, content: { "application/json": { schema: ref } } },
          responses: { 201: { description: "Created", content: { "application/json": { schema: ref } } } },
        },
      },
    },
    components: {
      schemas: {
        [name]: {
          type: "object",
          required: ["name"],
          properties: {
            name: { type: "string", maxLength: 50 },
            children: { type: "array", items: ref },
            parent: { anyOf: [ref, { type: "null" }] },
          },
        },
      },
    },
  };
  change?.(document);
  return document;
};

/** A tree that also refers to a forest of trees, and to a union that contains itself. */
const entangled = (chainType) =>
  treeDocument({
    change: (d) => {
      const s = d.components.schemas;
      s.Tree.properties.forest = { $ref: "#/components/schemas/Forest" };
      s.Tree.properties.chain = { $ref: "#/components/schemas/Chain" };
      s.Forest = { type: "object", properties: { trees: { type: "array", items: { $ref: "#/components/schemas/Tree" } } } };
      s.Chain = { anyOf: [{ $ref: "#/components/schemas/Chain" }, { type: chainType }] };
    },
  });

test("a recursive schema compared with itself finishes and reports nothing", (t) => {
  const run = check(t, treeDocument(), treeDocument());
  assert.equal(run.status, 0, run.output);
  assert.equal(run.stdout, "OK against file " + run.baseFile + ": no breaking change (info.version 0.1.0 -> 0.1.0).\n");
});

test("a change inside a recursive schema is reported once, where it is first met", (t) => {
  const run = check(t, treeDocument(), treeDocument({ change: (d) => delete d.components.schemas.Tree.properties.name }));
  assert.equal(run.status, 1, run.output);
  assert.deepEqual(run.stderr.trim().split("\n").slice(0, -1), ["BREAKING POST /trees: response 201 $.name: property removed"]);
  assert.match(run.summary, /^FAIL against file BASE: 1 breaking change and no version bump/);
});

test("a recursive schema under another name, or in one of the documents only, is compared without looping", (t) => {
  const renamed = check(t, treeDocument(), treeDocument({ name: "Node" }));
  assert.equal(renamed.status, 0, renamed.output);
  assert.match(renamed.summary, /^OK against file BASE: no breaking change/);

  // One level, then the end: a schema that recurses in only one of the two documents.
  const flat = treeDocument({ change: (d) => (d.components.schemas.Tree.properties = { name: { type: "string", maxLength: 50 } }) });
  const gained = check(t, flat, treeDocument());
  assert.equal(gained.status, 0, gained.output);
  const lost = check(t, treeDocument(), flat);
  assert.equal(lost.status, 1, lost.output);
  assert.deepEqual(lost.stderr.trim().split("\n").slice(0, -1), [
    "BREAKING POST /trees: response 201 $.children: property removed",
    "BREAKING POST /trees: response 201 $.parent: property removed",
  ]);
});

test("schemas that refer to each other, and a union that contains itself, are compared without looping", (t) => {
  const same = check(t, entangled("string"), entangled("string"));
  assert.equal(same.status, 0, same.output);
  assert.match(same.summary, /^OK against file BASE: no breaking change/);

  const changed = check(t, entangled("string"), entangled("integer"));
  assert.equal(changed.status, 1, changed.output);
  assert.deepEqual(changed.stderr.trim().split("\n").slice(0, -1), [
    "BREAKING POST /trees: request body $.chain: type changed string -> integer",
    "BREAKING POST /trees: response 201 $.chain: type changed string -> integer",
  ]);
});

test("a change inside a union that contains itself is reported once, where it is first met", (t) => {
  const union = (leaf) => ({
    openapi: "3.1.0",
    info: { title: "Unions", version: "0.1.0" },
    paths: {
      "/a": {
        post: {
          operationId: "create_a",
          requestBody: { required: true, content: { "application/json": { schema: { $ref: "#/components/schemas/U" } } } },
          responses: { 200: { description: "OK" } },
        },
      },
    },
    components: { schemas: { U: { anyOf: [{ type: leaf }, { type: "object", properties: { v: { $ref: "#/components/schemas/U" } } }] } } },
  });
  const run = check(t, union("string"), union("integer"));
  assert.equal(run.status, 1, run.output);
  assert.deepEqual(run.stderr.trim().split("\n").slice(0, -1), ["BREAKING POST /a: request body $: anyOf branch removed: string"]);
});

// ---- Output ----------------------------------------------------------------------------------------------------

test("the report is one line per finding, sorted, then one summary line", (t) => {
  const head = withVersion("0.1.0");
  delete route(head).post;
  get(head).responses[409] = problem("Conflict");
  delete del(head).responses[404];
  const run = check(t, withVersion("0.1.0"), head);
  assert.equal(run.status, 1);
  assert.deepEqual(run.stderr.replaceAll(run.baseFile, "BASE").trim().split("\n"), [
    breaking(CREATE, "operation", "removed"),
    notice(REMOVE, "response 404", "removed"),
    notice(LIST, "response 409", "added"),
    NO_BUMP("0.1.0", "0.1.0", "0.2.0"),
  ]);
});

test("notices alone pass, and are counted in the summary", (t) => {
  const head = withVersion("0.1.0");
  head.paths["/api/v1/items/{item_id}"].get = { operationId: "read_item", responses: { 200: json("Item") } };
  del(head).parameters[0].schema.default = "x";
  const run = check(t, withVersion("0.1.0"), head);
  assert.equal(run.status, 0, run.output);
  assert.equal(run.stderr, "");
  assert.deepEqual(run.stdout.replaceAll(run.baseFile, "BASE").trim().split("\n"), [
    notice(REMOVE, "parameter path item_id", 'default added: "x"'),
    notice("GET /api/v1/items/{item_id}", "operation", "added"),
    "OK against file BASE: no breaking change (info.version 0.1.0 -> 0.1.0); 2 notices.",
  ]);
});

// ---- No base document ------------------------------------------------------------------------------------------

test("a revision that does not exist: exit 3, the reason on stderr, nothing on stdout", (t) => {
  const dir = scratch(t);
  const run = cli(["--base", "no-such-revision-for-this-test", "--head-file", write(dir, "head.json", baseDocument())]);
  assert.equal(run.status, 3, run.output);
  assert.equal(run.stdout, "");
  assert.match(run.stderr, /^No base document to compare with: .*no-such-revision-for-this-test.*\.\n$/);
});

test("--require-base turns the missing base document into exit 1, with the same message", (t) => {
  const dir = scratch(t);
  const args = ["--base", "no-such-revision-for-this-test", "--head-file", write(dir, "head.json", baseDocument())];
  const plain = cli(args);
  const required = cli([...args, "--require-base"]);
  assert.equal(plain.status, 3, plain.output);
  assert.equal(required.status, 1, required.output);
  assert.equal(required.stderr, plain.stderr);
  assert.equal(required.stdout, "");
});

test("a base file that is missing, is not JSON, or is not a document: exit 3, and 1 with --require-base", (t) => {
  const dir = scratch(t);
  const headFile = write(dir, "head.json", baseDocument());
  const missing = path.join(dir, "missing.json");
  const run = cli(["--base-file", missing, "--head-file", headFile]);
  assert.equal(run.status, 3, run.output);
  assert.equal(run.stdout, "");
  assert.equal(run.stderr, `No base document to compare with: ${missing} cannot be read (no such file).\n`);
  assert.equal(cli(["--base-file", missing, "--head-file", headFile, "--require-base"]).status, 1);

  const broken = cli(["--base-file", write(dir, "broken.json", "{ not json"), "--head-file", headFile]);
  assert.equal(broken.status, 3, broken.output);
  assert.match(broken.stderr, /^No base document to compare with: .*broken\.json is not valid JSON \(.*\)\.\n$/);
  const list = cli(["--base-file", write(dir, "list.json", "[]"), "--head-file", headFile]);
  assert.equal(list.status, 3, list.output);
  assert.match(list.stderr, /^No base document to compare with: .*list\.json is not a JSON object\.\n$/);
});

test("CONTRACT_BASE names the revision when --base is absent, and --base wins over it", (t) => {
  const dir = scratch(t);
  const headFile = write(dir, "head.json", baseDocument());
  const fromEnvironment = cli(["--head-file", headFile], { CONTRACT_BASE: "no-such-revision-from-the-environment" });
  assert.equal(fromEnvironment.status, 3, fromEnvironment.output);
  assert.match(fromEnvironment.stderr, /no-such-revision-from-the-environment/);
  const flag = cli(["--base", "no-such-revision-from-the-flag", "--head-file", headFile], {
    CONTRACT_BASE: "no-such-revision-from-the-environment",
  });
  assert.equal(flag.status, 3, flag.output);
  assert.match(flag.stderr, /no-such-revision-from-the-flag/);
  assert.doesNotMatch(flag.stderr, /from-the-environment/);
});

test("an empty CONTRACT_BASE is the same as none: the base is HEAD", (t) => {
  const run = cli(["--head-file", write(scratch(t), "head.json", baseDocument())], { CONTRACT_BASE: "" });
  // Whatever HEAD holds here, it is HEAD that is read: a comparison where it can be, a missing base where not.
  assert.match(run.output, /HEAD/);
});

test("--require-base needs the base named: with no --base, no --base-file and an unset or empty CONTRACT_BASE it is a usage error, never HEAD", (t) => {
  const headFile = write(scratch(t), "head.json", baseDocument());
  // In CI the working tree is HEAD: falling back to it would compare the document with itself and pass.
  for (const env of [{}, { CONTRACT_BASE: "" }]) {
    const run = cli(["--head-file", headFile, "--require-base"], env);
    assert.equal(run.status, 2, run.output);
    assert.equal(run.stdout, "");
    assert.match(run.stderr, /^check-contract-compat: --require-base needs the base named: --base <revision>, --base-file <path>, or a non-empty CONTRACT_BASE\..*\nUsage: /);
  }
  // Named through CONTRACT_BASE it is read: here a revision that does not exist, so exit 1 (3 without --require-base).
  const named = cli(["--head-file", headFile, "--require-base"], { CONTRACT_BASE: "no-such-revision-for-this-test" });
  assert.equal(named.status, 1, named.output);
  assert.match(named.stderr, /^No base document to compare with: .*no-such-revision-for-this-test.*\.\n$/);
});

test("a revision that starts with a dash is not given to git as an option", (t) => {
  const run = cli(["--head-file", write(scratch(t), "head.json", baseDocument())], { CONTRACT_BASE: "--output=somewhere" });
  assert.equal(run.status, 3, run.output);
  assert.match(run.stderr, /the revision "--output=somewhere" starts with a dash/);
});

// ---- Usage and the head document -------------------------------------------------------------------------------

test("an unknown option or an option without its value is a usage error: exit 2, with the usage on stderr", () => {
  for (const args of [["--bogus"], ["--base"]]) {
    const run = cli(args);
    assert.equal(run.status, 2, `${args.join(" ")}: ${run.output}`);
    assert.equal(run.stdout, "");
    assert.match(run.stderr, /^check-contract-compat: .*\nUsage: node scripts\/check-contract-compat\.mjs/);
  }
});

test("--help prints the usage and exits 0", () => {
  const run = cli(["--help"]);
  assert.equal(run.status, 0, run.output);
  assert.match(run.stdout, /--base <revision>/);
  assert.match(run.stdout, /--require-base/);
});

test("an unreadable head document is exit 1, and a relative path starts at the repository root, not the working directory", (t) => {
  const dir = scratch(t);
  const baseFile = write(dir, "base.json", baseDocument());
  const missing = cli(["--base-file", baseFile, "--head-file", path.join(dir, "missing.json")]);
  assert.equal(missing.status, 1, missing.output);
  assert.match(missing.stderr, /^Cannot read the head document: .*missing\.json cannot be read \(no such file\)\.\n$/);
  // The head is read first, so that a broken head is never hidden behind a missing base.
  const broken = cli(["--base-file", path.join(dir, "missing.json"), "--head-file", write(dir, "broken.json", "{ not json")]);
  assert.equal(broken.status, 1, broken.output);
  assert.match(broken.stderr, /^Cannot read the head document: .*broken\.json is not valid JSON/);

  const head = write(dir, "head.json", baseDocument());
  const elsewhere = mkdtempSync(path.join(SCRATCH, "contract-compat-cwd-"));
  t.after(() => rmSync(elsewhere, { recursive: true, force: true }));
  const relative = cli(["--base-file", baseFile, "--head-file", path.relative(repo, head)], {}, { cwd: elsewhere });
  assert.equal(relative.status, 0, relative.output);
  assert.match(relative.stdout, /^OK against /);
});

test("it runs when reached through a symlink, where comparing argv[1] with import.meta.url would run nothing", { skip: process.platform === "win32" && "needs symlinks" }, (t) => {
  const link = path.join(scratch(t), "linked.mjs");
  symlinkSync(script, link);
  const run = cli(["--help"], {}, { script: link });
  assert.equal(run.status, 0, run.output);
  assert.match(run.stdout, /^Usage: node scripts\/check-contract-compat\.mjs/);
});

// ---- This repository -------------------------------------------------------------------------------------------

test("--base HEAD finds the base document in this repository; the working tree decides between 0 and 1, never 3", { skip: !hasHead && "this is not a git checkout" }, () => {
  const run = cli(["--base", "HEAD"]);
  assert.ok([0, 1].includes(run.status), `exit ${run.status}: ${run.output}`);
  assert.doesNotMatch(run.output, /No base document to compare with/);
});

test("the document committed at HEAD compared with itself reports nothing and exits 0, from a file and from git", { skip: !hasHead && "this is not a git checkout" }, (t) => {
  const shown = spawnSync("git", ["show", "HEAD:packages/contracts/openapi.json"], { cwd: repo, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  if (shown.status !== 0) {
    t.skip("HEAD has no packages/contracts/openapi.json");
    return;
  }
  const document = JSON.parse(shown.stdout);
  const { version } = document.info;
  assert.deepEqual(linesOf(compareContracts(document, structuredClone(document))), []);

  const file = write(scratch(t), "committed.json", shown.stdout);
  const fromFile = cli(["--base-file", file, "--head-file", file]);
  assert.equal(fromFile.status, 0, fromFile.output);
  assert.equal(fromFile.stdout, `OK against file ${file}: no breaking change (info.version ${version} -> ${version}).\n`);
  // The same document read through `git show` instead of a file.
  const fromGit = cli(["--base", "HEAD", "--head-file", file]);
  assert.equal(fromGit.status, 0, fromGit.output);
  assert.equal(fromGit.stdout, `OK against HEAD: no breaking change (info.version ${version} -> ${version}).\n`);
});

// ---- check-contracts.mjs ---------------------------------------------------------------------------------------

test("contracts:check names the generator that failed and shows its stderr, and cleans up after itself", { skip: process.platform === "win32" && "needs a shell script" }, (t) => {
  const dir = scratch(t);
  const bin = path.join(dir, "bin");
  const temporary = path.join(dir, "tmp");
  mkdirSync(bin);
  mkdirSync(temporary);
  const fakeUv = path.join(bin, "uv");
  writeFileSync(fakeUv, '#!/bin/sh\necho "fake uv: could not resolve the environment" >&2\nexit 3\n');
  chmodSync(fakeUv, 0o755);
  const run = spawnSync(process.execPath, [path.join(repo, "scripts/check-contracts.mjs")], {
    encoding: "utf8",
    env: { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}`, TMPDIR: temporary },
    timeout: 30_000,
  });
  assert.equal(run.status, 1, run.stderr);
  assert.match(run.stderr, /^`uv run python -m app\.cli openapi --output .*` failed in apps\/api \(exit status 3\)\.\nfake uv: could not resolve the environment\n$/);
  assert.deepEqual(readdirSync(temporary), [], "the scratch folder of the check was left behind");
});

test("contracts:check names the stale files and cleans up after itself", { skip: process.platform === "win32" && "needs a shell script" }, (t) => {
  const dir = scratch(t);
  const bin = path.join(dir, "bin");
  const temporary = path.join(dir, "tmp");
  mkdirSync(bin);
  mkdirSync(temporary);
  // Generators that succeed and write what no committed file holds: the value after --output (uv) or -o (pnpm).
  for (const [name, flag, content] of [["uv", "--output", "{}"], ["pnpm", "-o", "export {};"]]) {
    const fake = path.join(bin, name);
    writeFileSync(fake, `#!/bin/sh\nwhile [ "$#" -gt 0 ]; do\n  if [ "$1" = "${flag}" ]; then echo '${content}' > "$2"; exit 0; fi\n  shift\ndone\nexit 9\n`);
    chmodSync(fake, 0o755);
  }
  const run = spawnSync(process.execPath, [path.join(repo, "scripts/check-contracts.mjs")], {
    encoding: "utf8",
    env: { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}`, TMPDIR: temporary },
    timeout: 30_000,
  });
  assert.equal(run.status, 1, run.stderr);
  assert.equal(
    run.stderr,
    "API contracts are out of date. Run `pnpm contracts` and commit the result:\n" +
      "  - packages/contracts/openapi.json\n  - apps/web/src/lib/api/schema.d.ts\n",
  );
  assert.deepEqual(readdirSync(temporary), [], "the scratch folder of the check was left behind");
});
