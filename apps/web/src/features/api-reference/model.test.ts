// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { buildReference, type Operation, type Reference } from "./model";

/**
 * KEY-13: what the reference page is built from. The committed document is read as it is, so an app that left packs out
 * is held to the same rules as the template, with fewer operations. Then documents made up here, for each construct the
 * page shows and for each it does not know: a construct it cannot show must fail, never be left out.
 */
type Json = Record<string, unknown>;

const contract = JSON.parse(
  readFileSync(path.resolve(import.meta.dirname, "../../../../../packages/contracts/openapi.json"), "utf8"),
) as { paths: Record<string, Record<string, { security?: Record<string, string[]>[] }>> };

/** Every operation of the committed document that takes a key, with the scopes its requirement names. */
const takingKeys = () =>
  Object.entries(contract.paths).flatMap(([route, item]) =>
    Object.entries(item).flatMap(([method, operation]) => {
      const requirement = operation.security?.find((one) => "apiKeyAuth" in one);
      return requirement
        ? [{ endpoint: `${method.toUpperCase()} ${route}`, scopes: requirement.apiKeyAuth }]
        : [];
    }),
  );

const operationsOf = (reference: Reference): Operation[] => reference.tags.flatMap((tag) => tag.operations);
const endpoint = ({ method, path: route }: Operation) => `${method} ${route}`;

describe("the committed document", () => {
  const reference = buildReference(contract);

  it("lists each operation that takes a key once, and no other", () => {
    expect(takingKeys().length).toBeGreaterThan(0);
    expect(operationsOf(reference).map(endpoint).sort()).toEqual(
      takingKeys()
        .map((one) => one.endpoint)
        .sort(),
    );
  });

  it("gives each operation the scopes of its requirement", () => {
    const scopes = Object.fromEntries(operationsOf(reference).map((one) => [endpoint(one), one.scopes]));
    expect(scopes).toEqual(Object.fromEntries(takingKeys().map((one) => [one.endpoint, one.scopes])));
  });

  it("gives each tag and each operation an address of its own", () => {
    const slugs = reference.tags.map((tag) => tag.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    for (const slug of slugs) expect(slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
    const ids = operationsOf(reference).map((one) => one.id);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it("gives each operation a curl example that reads the key from a variable", () => {
    for (const operation of operationsOf(reference)) {
      expect(operation.example).toContain('-H "Authorization: Bearer $API_KEY"');
      // Nothing that a shell would take for the end of a quoted word.
      expect(operation.example).not.toMatch(/\{[a-z_]+\}/);
    }
  });

  it("describes the form of an error and its codes", () => {
    expect(reference.problem.fields?.map((field) => field.name)).toEqual(
      expect.arrayContaining(["type", "title", "status", "code", "detail", "request_id"]),
    );
    const code = reference.problem.fields?.find((field) => field.name === "code")?.shape;
    expect(code?.constraints.join()).toContain('"UNAUTHENTICATED"');
  });
});

const ref = (name: string) => ({ $ref: `#/components/schemas/${name}` });
const json = (schema: Json) => ({ "application/json": { schema } });
const answer = (schema: Json) => ({ "200": { description: "Done", content: json(schema) } });
const problem = {
  "404": { description: "Not Found", content: { "application/problem+json": { schema: ref("Problem") } } },
};

/** A document with one operation that takes a key, as `GET /api/v1/notes` unless told otherwise. */
function fixture({
  operation = {},
  schemas = {},
  route = "/api/v1/notes",
  method = "get",
}: {
  operation?: Json;
  schemas?: Record<string, Json>;
  route?: string;
  method?: string;
} = {}) {
  return {
    openapi: "3.1.0",
    info: { title: "Notes API", version: "0.1.0", description: "About." },
    components: {
      schemas: {
        Problem: { type: "object", properties: { code: ref("ErrorCode") }, required: ["code"] },
        ErrorCode: { type: "string", enum: ["NOT_FOUND"] },
        ...schemas,
      },
      securitySchemes: {
        bearerAuth: { type: "http", scheme: "bearer" },
        apiKeyAuth: { type: "http", scheme: "bearer" },
      },
    },
    paths: {
      [route]: {
        [method]: {
          tags: ["notes"],
          operationId: "list_notes",
          summary: "List Notes",
          description: "List the notes.",
          security: [{ bearerAuth: [] }, { apiKeyAuth: ["note:read"] }],
          responses: { ...answer({ type: "string" }), ...problem },
          ...operation,
        },
      },
    } as Record<string, Json>,
  };
}

const only = (document: unknown): Operation => {
  const found = operationsOf(buildReference(document));
  expect(found).toHaveLength(1);
  return found[0]!;
};

describe("what a value is shown as", () => {
  const shown = (schema: Json, schemas: Record<string, Json> = {}) =>
    only(fixture({ operation: { responses: answer(schema) }, schemas })).answers[0]!.shape!;

  it.each<[string, Json, string, string[]]>([
    [
      "a string with bounds",
      { type: "string", minLength: 1, maxLength: 120 },
      "string",
      ["1 to 120 characters"],
    ],
    ["a string with a ceiling alone", { type: "string", maxLength: 1 }, "string", ["at most 1 character"]],
    ["a string with a floor alone", { type: "string", minLength: 2 }, "string", ["at least 2 characters"]],
    ["a UUID", { type: "string", format: "uuid" }, "string (uuid)", []],
    ["a number with bounds", { type: "integer", minimum: 1, maximum: 100 }, "integer", ["1 to 100"]],
    ["a floor above zero", { type: "number", exclusiveMinimum: 0 }, "number", ["more than 0"]],
    ["a ceiling below ten", { type: "number", exclusiveMaximum: 10 }, "number", ["less than 10"]],
    ["a step", { type: "integer", multipleOf: 5 }, "integer", ["a multiple of 5"]],
    [
      "a floor written as a float",
      { type: "integer", minimum: 2147483647.0 },
      "integer",
      ["at least 2147483647"],
    ],
    ["a default", { type: "integer", default: 20 }, "integer", ["default 20"]],
    ["a pattern", { type: "string", pattern: "^a+$" }, "string", ["matches ^a+$"]],
    ["a choice", { type: "string", enum: ["a", "b"] }, "string", ['one of "a", "b"']],
    ["a fixed value", { type: "string", const: "PUT" }, '"PUT"', []],
    ["a flag that is always true", { type: "boolean", const: true }, "true", []],
    ["a value that may be null", { anyOf: [{ type: "string" }, { type: "null" }] }, "string or null", []],
    [
      "a list",
      { type: "array", items: { type: "string" }, minItems: 1, maxItems: 3, uniqueItems: true },
      "array of string",
      ["1 to 3 items", "no item twice"],
    ],
    [
      "a list with a floor alone",
      { type: "array", items: { type: "string" }, minItems: 1 },
      "array of string",
      ["at least 1 item"],
    ],
    ["a map", { type: "object", additionalProperties: { type: "boolean" } }, "object of boolean", []],
    ["any object", { type: "object" }, "object", []],
    ["any value", {}, "any value", []],
    ["null", { type: "null" }, "null", []],
  ])("says what %s is", (_case, schema, type, constraints) => {
    const shape = shown(schema);
    expect([shape.type, shape.constraints]).toEqual([type, constraints]);
  });

  it("names the fields of an object, which of them are required, and what else it takes", () => {
    const shape = shown(ref("Note"), {
      Note: {
        type: "object",
        title: "Note",
        description: "A note.",
        additionalProperties: false,
        properties: { id: { type: "string" }, body: { type: "string", description: "The `text`." } },
        required: ["id"],
      },
    });
    expect(shape).toMatchObject({
      type: "object (Note)",
      description: "A note.",
      constraints: ["no other fields"],
    });
    expect(shape.fields).toMatchObject([
      { name: "id", required: true },
      { name: "body", required: false, shape: { description: "The `text`." } },
    ]);
  });

  it("opens a list's items, a map's values and each variant of a union", () => {
    const item = { type: "object", properties: { x: { type: "integer" } } };
    expect(shown({ type: "array", items: item }).items?.fields?.[0]?.name).toBe("x");
    expect(shown({ type: "object", additionalProperties: item }).items?.fields?.[0]?.name).toBe("x");
    const union = shown({ anyOf: [ref("A"), ref("B")] }, { A: item, B: { type: "string" } });
    expect(union.type).toBe("one of");
    expect(union.variants?.map((variant) => variant.type)).toEqual(["object (A)", "string (B)"]);
  });

  it("keeps what is said beside a reference, over what the component says", () => {
    const shape = shown(
      { $ref: "#/components/schemas/Note", description: "The note made.", deprecated: true },
      { Note: { type: "object", description: "A note.", properties: {} } },
    );
    expect(shape).toMatchObject({ description: "The note made.", deprecated: true });
  });

  it("names a shape that holds itself instead of going round", () => {
    const shape = shown(ref("Node"), {
      Node: { type: "object", properties: { children: { type: "array", items: ref("Node") } } },
    });
    const children = shape.fields![0]!.shape;
    expect(children.type).toBe("array of object (Node)");
    expect(children.items).toBeUndefined();
    expect(children.constraints).toContain("each the same shape as above");
  });
});

describe("an operation", () => {
  it("is shown with its parameters, its body, its answers and what it refuses with", () => {
    const operation = only(
      fixture({
        method: "post",
        route: "/api/v1/orgs/{org_id}/notes",
        operation: {
          deprecated: true,
          parameters: [
            { in: "path", name: "org_id", required: true, schema: { type: "string" } },
            {
              in: "header",
              name: "Idempotency-Key",
              required: false,
              description: "Once.",
              schema: { type: "string" },
            },
          ],
          requestBody: { required: true, content: json({ type: "object", properties: {} }) },
          responses: {
            "201": {
              description: "Created",
              content: json({ type: "string" }),
              headers: { "Idempotent-Replayed": { description: "Sent again.", schema: { type: "string" } } },
            },
            "204": { description: "Nothing" },
            ...problem,
            "422": {
              description: "Validation Error",
              content: { "application/problem+json": { schema: ref("ValidationProblem") } },
            },
          },
        },
        schemas: {
          ValidationProblem: {
            type: "object",
            properties: { code: { type: "string", const: "VALIDATION_FAILED" } },
          },
        },
      }),
    );
    expect(operation).toMatchObject({
      method: "POST",
      path: "/api/v1/orgs/{org_id}/notes",
      context: "organization",
      deprecated: true,
      scopes: ["note:read"],
    });
    expect(operation.parameters.map((one) => [one.in, one.name, one.required])).toEqual([
      ["path", "org_id", true],
      ["header", "Idempotency-Key", false],
    ]);
    expect(operation.body).toMatchObject({ required: true, media: "application/json" });
    expect(operation.answers.map((one) => one.status)).toEqual([201, 204]);
    expect(operation.answers[0]!.headers).toEqual([
      expect.objectContaining({ name: "Idempotent-Replayed", description: "Sent again." }),
    ]);
    expect(operation.refusals.map((one) => [one.status, one.form, one.code])).toEqual([
      [404, "Problem", undefined],
      [422, "ValidationProblem", "VALIDATION_FAILED"],
    ]);
    expect(operation.refusals.every((one) => one.shape === undefined)).toBe(true);
  });

  it("shows the fields of a refusal that is not a problem", () => {
    const operation = only(
      fixture({
        operation: {
          responses: {
            "409": {
              description: "Conflict",
              content: json({ type: "object", properties: { holder: { type: "string" } } }),
            },
          },
        },
      }),
    );
    expect(operation.refusals[0]!.shape?.fields?.[0]?.name).toBe("holder");
  });

  it.each([
    ["/api/v1/notes", ["note:read"], "own"],
    ["/api/v1/orgs/{org_id}/notes", ["note:read"], "organization"],
    ["/api/v1/api-keys/current", [], "any"],
  ])("at %s with the scopes %j takes a key of kind %s", (route, scopes, context) => {
    const operation = only(fixture({ route, operation: { security: [{ apiKeyAuth: scopes }] } }));
    expect(operation.context).toBe(context);
  });

  it("is left out when it takes no key, whatever else it holds", () => {
    const document = fixture();
    document.paths["/api/v1/webhooks/clerk"] = {
      post: { security: [{ bearerAuth: [] }], callbacks: {}, requestBody: { content: { "text/csv": {} } } },
    };
    document.paths["/api/v1/health"] = { get: {}, parameters: [] };
    expect(operationsOf(buildReference(document)).map(endpoint)).toEqual(["GET /api/v1/notes"]);
  });

  it("orders its tags by name, and in each the personal paths before the organization's", () => {
    const document = fixture();
    const entry = document.paths["/api/v1/notes"] as { get: Json };
    const op = (operationId: string, tag: string) => ({ get: { ...entry.get, operationId, tags: [tag] } });
    document.paths = {
      "/api/v1/orgs/{org_id}/notes": op("list_org_notes", "notes"),
      "/api/v1/notes": op("list_notes", "notes"),
      "/api/v1/audit": op("list_audit", "audit log"),
    };
    const reference = buildReference(document);
    expect(reference.tags.map((tag) => [tag.name, tag.slug])).toEqual([
      ["audit log", "audit-log"],
      ["notes", "notes"],
    ]);
    expect(reference.tags[1]!.operations.map((one) => one.path)).toEqual([
      "/api/v1/notes",
      "/api/v1/orgs/{org_id}/notes",
    ]);
  });
});

describe("the Idempotency-Key header", () => {
  const withKey = (description?: string) => ({
    parameters: [
      { in: "header", name: "Idempotency-Key", ...(description ? { description } : {}), schema: {} },
    ],
  });
  const described = (...descriptions: (string | undefined)[]) => {
    const document = fixture();
    const entry = document.paths["/api/v1/notes"] as { get: Json };
    document.paths = Object.fromEntries(
      descriptions.map((description, index) => [
        `/api/v1/notes/${index}`,
        { get: { ...entry.get, operationId: `op_${index}`, ...withKey(description) } },
      ]),
    );
    return buildReference(document).idempotencyKey;
  };

  it("is described once when the operations that describe it agree", () => {
    expect(described("Once.", undefined, "Once.")).toBe("Once.");
  });

  it("is described at each operation when they do not", () => {
    expect(described("Once.", "Twice.")).toBeUndefined();
  });
});

describe("the curl example", () => {
  const body = (schema: Json) => ({ requestBody: { required: true, content: json(schema) } });

  it("reads the key, the address and the path's values from variables", () => {
    const { example } = only(
      fixture({
        method: "delete",
        route: "/api/v1/orgs/{org_id}/notes/{note_id}",
        operation: {
          parameters: [
            { in: "path", name: "org_id", required: true, schema: { type: "string" } },
            { in: "path", name: "note_id", required: true, schema: { type: "string" } },
          ],
        },
      }),
    );
    expect(example).toBe(
      'curl -X DELETE "$APP_URL/api/v1/orgs/$ORG_ID/notes/$NOTE_ID" \\\n  -H "Authorization: Bearer $API_KEY"',
    );
  });

  it("asks for the query parameters and headers it cannot do without, and no other", () => {
    const { example } = only(
      fixture({
        operation: {
          parameters: [
            { in: "query", name: "since", required: true, schema: { type: "string" } },
            { in: "query", name: "limit", required: false, schema: { type: "integer" } },
            { in: "header", name: "X-Reason", required: true, schema: { type: "string" } },
          ],
        },
      }),
    );
    expect(example).toBe(
      'curl "$APP_URL/api/v1/notes?since=$SINCE" \\\n  -H "Authorization: Bearer $API_KEY" \\\n  -H "X-Reason: $X_REASON"',
    );
  });

  const sent = (schema: Json, schemas: Record<string, Json> = {}) => {
    const { example } = only(fixture({ method: "post", operation: body(schema), schemas }));
    return example.slice(example.indexOf("-d ") + 3);
  };

  it("sends the required fields, each with a value of its kind", () => {
    expect(
      sent(ref("Note"), {
        Note: {
          type: "object",
          required: ["id", "title", "size", "ratio", "done", "kind", "tags", "owner", "when", "at"],
          properties: {
            id: { type: "string", format: "uuid" },
            title: { type: "string" },
            size: { type: "integer", minimum: 5 },
            ratio: { type: "number", exclusiveMinimum: 0, maximum: 0.5 },
            done: { type: "boolean" },
            kind: { type: "string", enum: ["a", "b"] },
            tags: { type: "array", items: { type: "string" } },
            owner: { anyOf: [ref("Owner"), { type: "null" }] },
            when: { type: "string", format: "date-time" },
            at: { type: "string", const: "now" },
            skipped: { type: "string" },
          },
        },
        Owner: { type: "object", properties: { name: { type: "string" } }, required: ["name"] },
      }),
    ).toBe(
      `'{"id":"00000000-0000-0000-0000-000000000000","title":"<title>","size":5,"ratio":0.5,"done":true,"kind":"a","tags":["<tags>"],"owner":{"name":"<name>"},"when":"2027-01-01T00:00:00Z","at":"now"}'`,
    );
  });

  // Fields that are alternatives to each other are all optional: all of them at once would be refused.
  it("sends one field when none is required", () => {
    expect(sent({ type: "object", properties: { a: { type: "integer" }, b: { type: "boolean" } } })).toBe(
      `'{"a":1}'`,
    );
    expect(sent({ type: "object" })).toBe(`'{}'`);
  });

  it("keeps a quote from ending the body it is in", () => {
    expect(
      sent({ type: "object", required: ["q"], properties: { q: { type: "string", enum: ["it's"] } } }),
    ).toBe(`'{"q":"it'\\''s"}'`);
  });

  it("keeps a shell from reading a path's own characters", () => {
    const { example } = only(fixture({ route: '/api/v1/a"$b`c' }));
    expect(example).toContain('curl "$APP_URL/api/v1/a\\"\\$b\\`c"');
  });

  it("does not buffer a stream of events", () => {
    const { example } = only(
      fixture({
        method: "post",
        operation: {
          responses: {
            "200": {
              description: "Events",
              content: { "text/event-stream": { schema: { type: "string" } } },
            },
          },
        },
      }),
    );
    expect(example).toContain("curl -N -X POST ");
  });
});

describe("a document the page cannot show whole", () => {
  const onAnswer = (schema: Json) => fixture({ operation: { responses: answer(schema) } });
  const withOperation = (operation: Json) => fixture({ operation });
  const twoTags = () => {
    const document = fixture();
    const entry = document.paths["/api/v1/notes"] as { get: Json };
    document.paths["/api/v1/more"] = { get: { ...entry.get, operationId: "more", tags: ["Notes"] } };
    return document;
  };

  it.each<[string, () => unknown, RegExp]>([
    [
      "a schema keyword it does not know",
      () => onAnswer({ type: "string", contentEncoding: "base64" }),
      /contentEncoding/,
    ],
    ["a discriminated union", () => onAnswer({ oneOf: [] }), /oneOf/],
    ["a list of types", () => onAnswer({ type: ["string", "null"] }), /type/],
    ["a type of no kind", () => onAnswer({ type: "date" }), /date/],
    ["a tuple", () => onAnswer({ type: "array", prefixItems: [] }), /prefixItems/],
    ["a reference to nothing", () => onAnswer(ref("Gone")), /Gone/],
    ["a reference elsewhere", () => onAnswer({ $ref: "#/components/parameters/Page" }), /parameters\/Page/],
    [
      "a constraint beside a reference",
      () => onAnswer({ $ref: "#/components/schemas/ErrorCode", maxLength: 3 }),
      /maxLength/,
    ],
    ["an operation with a callback", () => withOperation({ callbacks: {} }), /callbacks/],
    [
      "a parameter in a cookie",
      () => withOperation({ parameters: [{ in: "cookie", name: "a", schema: {} }] }),
      /cookie/,
    ],
    [
      "a parameter written another way",
      () => withOperation({ parameters: [{ in: "query", name: "a", style: "form", schema: {} }] }),
      /style/,
    ],
    [
      "a body of another media type",
      () => withOperation({ requestBody: { content: { "multipart/form-data": { schema: {} } } } }),
      /multipart\/form-data/,
    ],
    [
      "a body with an encoding",
      () => withOperation({ requestBody: { content: { "application/json": { schema: {}, encoding: {} } } } }),
      /encoding/,
    ],
    [
      "an answer of another media type",
      () =>
        withOperation({
          responses: { "200": { description: "d", content: { "text/csv": { schema: {} } } } },
        }),
      /text\/csv/,
    ],
    [
      "an answer for any status",
      () => withOperation({ responses: { default: { description: "d" } } }),
      /default/,
    ],
    [
      "an answer with a link",
      () => withOperation({ responses: { "200": { description: "d", links: {} } } }),
      /links/,
    ],
    [
      "a header of another form",
      () => withOperation({ responses: { "200": { description: "d", headers: { A: { content: {} } } } } }),
      /content/,
    ],
    [
      "two schemes at once",
      () => withOperation({ security: [{ bearerAuth: [], apiKeyAuth: [] }] }),
      /security/,
    ],
    ["another scheme", () => withOperation({ security: [{ apiKeyAuth: [] }, { oauth: [] }] }), /oauth/],
    [
      "two key requirements",
      () => withOperation({ security: [{ apiKeyAuth: ["a"] }, { apiKeyAuth: ["b"] }] }),
      /security/,
    ],
    ["no tag", () => withOperation({ tags: [] }), /tag/],
    ["two tags", () => withOperation({ tags: ["a", "b"] }), /tag/],
    ["two tags at one address", twoTags, /notes/],
    ["a tag with no address", () => withOperation({ tags: ["!"] }), /tag/],
    ["no operation ID", () => withOperation({ operationId: undefined }), /operationId/],
    [
      "a path item with parameters",
      () => {
        const document = fixture();
        (document.paths["/api/v1/notes"] as Json).parameters = [];
        return document;
      },
      /parameters/,
    ],
    [
      "a key sent in another header",
      () => {
        const document = fixture();
        document.components.securitySchemes.apiKeyAuth = { type: "apiKey", scheme: "bearer" };
        return document;
      },
      /apiKeyAuth/,
    ],
    ["webhooks of its own", () => ({ ...fixture(), webhooks: {} }), /webhooks/],
    [
      "shared parameters",
      () => {
        const document = fixture();
        return { ...document, components: { ...document.components, parameters: {} } };
      },
      /parameters/,
    ],
    ["another version of OpenAPI", () => ({ ...fixture(), openapi: "3.0.3" }), /3\.0\.3/],
  ])("fails on %s", (_case, document, named) => {
    expect(() => buildReference(document())).toThrow(named);
  });

  it("says where it is and what to change", () => {
    expect(() => buildReference(onAnswer({ type: "string", examples: ["a"] }))).toThrow(
      /"examples".*GET \/api\/v1\/notes 200.*features\/api-reference/s,
    );
  });
});
