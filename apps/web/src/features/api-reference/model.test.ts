// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { buildReference, type Operation, type Reference } from "./model";
// pack:template:start
// What only the test of this repository's own document walks.
import type { Content, Shape } from "./model";
// pack:template:end

/**
 * KEY-11: what the reference page is built from. The committed document is read as it is, so an app that left packs out
 * is held to the same rules as the template, with fewer operations. Then documents made up here, for each construct the
 * page shows and for each it has no words for: that one is shown as the document writes it, never left out or guessed,
 * and no construct stops the build.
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
    expect(takingKeys()).not.toEqual([]); // pack:template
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
    expect(reference.problem?.fields?.map((field) => field.name)).toEqual(
      expect.arrayContaining(["type", "title", "status", "code", "detail", "request_id"]),
    );
    const code = reference.problem?.fields?.find((field) => field.name === "code")?.shape;
    expect(code?.constraints.join()).toContain('"UNAUTHENTICATED"');
  });
});

// pack:template:start
/** Every place where the page falls back on the document's own JSON, or makes no example. */
function fallbacks(reference: Reference): string[] {
  const places: string[] = [];
  const say = (at: string, what: unknown) => what && places.push(`${at}: ${JSON.stringify(what)}`);
  const shape = (one: Shape | undefined, at: string): void => {
    if (!one) return;
    say(at, one.written);
    for (const field of one.fields ?? []) shape(field.shape, `${at} > ${field.name}`);
    shape(one.items, `${at} > items`);
    one.variants?.forEach((variant, index) => shape(variant, `${at} > ${index}`));
  };
  const contents = (all: Content[], at: string) => {
    for (const { media, shape: held, other } of all) {
      if (!["application/json", "application/problem+json", "text/event-stream"].includes(media))
        say(at, media);
      say(at, other);
      shape(held, at);
    }
  };
  say("the document", reference.other);
  say("the key", reference.keyScheme);
  shape(reference.problem, "Problem");
  shape(reference.validationProblem, "ValidationProblem");
  for (const tag of reference.tags) {
    if (tag.name === "other operations") say(tag.name, tag.operations.map(endpoint));
    for (const operation of tag.operations) {
      const at = endpoint(operation);
      say(at, operation.other);
      say(at, operation.alsoTagged.length && operation.alsoTagged);
      say(at, !operation.scopes && "no scopes read");
      say(at, operation.example.includes("<no example") && "no example");
      for (const parameter of operation.parameters) {
        say(at, !["path", "query", "header"].includes(parameter.in) && `a parameter in ${parameter.in}`);
        say(at, parameter.other);
        shape(parameter.shape, `${at} ${parameter.name}`);
      }
      say(at, operation.body?.other);
      contents(operation.body?.contents ?? [], `${at} body`);
      for (const answer of [...operation.answers, ...operation.refusals]) {
        say(`${at} ${answer.status}`, answer.other);
        contents(answer.contents, `${at} ${answer.status}`);
        for (const header of answer.headers) {
          say(`${at} ${header.name}`, header.other);
          shape(header.shape, `${at} ${header.name}`);
        }
      }
    }
  }
  return places;
}

describe("the template's own API", () => {
  it("is shown in the page's words throughout, with an example for every body", () => {
    expect(fallbacks(buildReference(contract))).toEqual([]);
  });
});
// pack:template:end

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
    only(fixture({ operation: { responses: answer(schema) }, schemas })).answers[0]!.contents[0]!.shape!;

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
    [
      "a string of one length",
      { type: "string", minLength: 3, maxLength: 3 },
      "string",
      ["exactly 3 characters"],
    ],
    ["a value with examples", { type: "string", examples: ["a", "b"] }, "string", ['for example "a", "b"']],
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
    expect(operation.body).toMatchObject({ required: true, contents: [{ media: "application/json" }] });
    expect(operation.answers.map((one) => one.status)).toEqual(["201", "204"]);
    expect(operation.answers[0]!.headers).toEqual([
      expect.objectContaining({ name: "Idempotent-Replayed", description: "Sent again." }),
    ]);
    expect(operation.refusals.map((one) => [one.status, one.form, one.code])).toEqual([
      ["404", "Problem", undefined],
      ["422", "ValidationProblem", "VALIDATION_FAILED"],
    ]);
    expect(operation.refusals.flatMap((one) => one.contents)).toEqual([]);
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
    expect(operation.refusals[0]!.contents[0]!.shape?.fields?.[0]?.name).toBe("holder");
  });

  it.each<[string, Json]>([
    ["an example beside it", { "application/problem+json": { schema: ref("Problem"), example: { a: 1 } } }],
    ["another body beside it", { "application/problem+json": { schema: ref("Problem") }, "text/plain": {} }],
  ])("shows a refusal as it is written when the error's form has %s", (_case, content) => {
    const [refusal] = only(
      fixture({ operation: { responses: { "409": { description: "Conflict", content } } } }),
    ).refusals;
    expect(refusal!.form).toBeUndefined();
    expect(refusal!.contents.map((one) => one.media)).toEqual(Object.keys(content));
  });

  it("counts a server's failure among what it refuses with", () => {
    const operation = only(
      fixture({
        operation: {
          responses: { "200": { description: "d" }, "503": { description: "Later" }, ...problem },
        },
      }),
    );
    expect(operation.answers.map((one) => one.status)).toEqual(["200"]);
    expect(operation.refusals.map((one) => one.status)).toEqual(["404", "503"]);
  });

  it("says once what a parameter's description and its schema both say", () => {
    const schema = { type: "string", description: "Since when." };
    const [parameter] = only(
      fixture({
        operation: { parameters: [{ in: "query", name: "since", description: "Since when.", schema }] },
      }),
    ).parameters;
    expect([parameter!.description, parameter!.shape?.description]).toEqual(["Since when.", undefined]);
  });

  it.each([
    ["/api/v1/notes", ["note:read"], "own"],
    ["/api/v1/orgs/{org_id}/notes", ["note:read"], "organization"],
    // As the template's document writes it: the path alone tells whose key it takes, and never that any will do.
    ["/api/v1/notes", [], "own"],
    ["/api/v1/orgs/{org_id}/notes", [], "organization"],
  ])("at %s with the scopes %j takes a key of kind %s", (route, scopes, context) => {
    const operation = only(fixture({ route, operation: { security: [{ apiKeyAuth: scopes }] } }));
    expect([operation.scopes, operation.context]).toEqual([scopes, context]);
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
      "/api/v1/projects": op("list_projects", "notes"),
      "/api/v1/audit": op("list_audit", "audit log"),
    };
    const reference = buildReference(document);
    expect(reference.tags.map((tag) => [tag.name, tag.slug])).toEqual([
      ["audit log", "audit-log"],
      ["notes", "notes"],
    ]);
    expect(reference.tags[1]!.operations.map((one) => one.path)).toEqual([
      "/api/v1/notes",
      "/api/v1/projects",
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

  it("stays under a ceiling that is not itself allowed, and passes over a null that comes first", () => {
    const owner = { type: "object", properties: { name: { type: "string" } }, required: ["name"] };
    expect(
      sent({
        type: "object",
        required: ["n", "owner"],
        properties: {
          n: { type: "integer", exclusiveMaximum: 1 },
          owner: { anyOf: [{ type: "null" }, owner] },
        },
      }),
    ).toBe(`'{"n":0,"owner":{"name":"<name>"}}'`);
  });

  it("is made of the JSON body where there are others too", () => {
    const content = {
      "multipart/form-data": { schema: { type: "object" } },
      ...json({ type: "object", required: ["q"], properties: { q: { type: "boolean" } } }),
    };
    const { example } = only(fixture({ method: "post", operation: { requestBody: { content } } }));
    expect(example).toContain('-H "Content-Type: application/json"');
    expect(example).toContain(`-d '{"q":true}'`);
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

const shapeOfAnswer = (schema: Json, schemas: Record<string, Json> = {}) =>
  only(fixture({ operation: { responses: answer(schema) }, schemas })).answers[0]!.contents[0]!.shape!;

describe("a schema the page has no words for", () => {
  const cat = { type: "object", required: ["kind"], properties: { kind: { type: "string", const: "cat" } } };
  const dog = { type: "object", properties: { kind: { type: "string", const: "dog", default: "dog" } } };

  it.each<[string, Json]>([
    ["a keyword it does not know", { type: "string", contentEncoding: "base64" }],
    ["a tuple", { type: "array", prefixItems: [{ type: "string" }] }],
    ["a map with constrained keys", { type: "object", patternProperties: { "^x-": { type: "string" } } }],
    ["a rule for the keys", { type: "object", propertyNames: { maxLength: 3 } }],
    ["a list of types", { type: ["string", "null"] }],
    ["a type of no kind", { type: "date" }],
    ["a reference to nothing", ref("Gone")],
    ["a reference elsewhere", { $ref: "#/components/parameters/Page" }],
    ["a constraint beside a reference", { $ref: "#/components/schemas/ErrorCode", maxLength: 3 }],
    ["items of what is no array", { type: "string", items: { type: "string" } }],
    ["a bound that is no number", { type: "number", exclusiveMinimum: true }],
    ["a required field without a schema", { type: "object", required: ["a"], properties: {} }],
    ["required fields it says nothing of", { type: "object", required: ["a"] }],
    ["a union with fields of its own", { oneOf: [{}], properties: { a: { type: "string" } } }],
    ["a discriminator said another way", { oneOf: [{}, {}], discriminator: { propertyName: "k", x: 1 } }],
  ])("is shown as its JSON where the shape would stand: %s", (_case, schema) => {
    const shape = shapeOfAnswer(schema);
    expect(shape.type).toBe("schema");
    expect(JSON.parse(shape.written!)).toEqual(schema);
  });

  it("leaves the shape around it in words, and names the component it stands in", () => {
    const shape = shapeOfAnswer(ref("Note"), {
      Note: { type: "object", properties: { id: { type: "string" }, at: ref("Point") } },
      Point: { type: "array", prefixItems: [{ type: "number" }] },
    });
    expect(shape.written).toBeUndefined();
    expect(shape.fields!.map((field) => field.shape.type)).toEqual(["string", "schema (Point)"]);
    expect(shape.fields![1]!.shape.written).toContain("prefixItems");
    const list = shapeOfAnswer({ type: "array", items: { type: "string", format: 1 } });
    expect(list.type).toBe("array of schema");
    expect(list.items?.written).toContain('"format": 1');
  });

  it("opens each variant of a union told apart by a field, and says which value is which", () => {
    const shape = shapeOfAnswer(
      {
        oneOf: [ref("Cat"), ref("Dog")],
        discriminator: {
          propertyName: "kind",
          mapping: { cat: "#/components/schemas/Cat", dog: "#/components/schemas/Dog" },
        },
      },
      { Cat: cat, Dog: dog },
    );
    expect(shape.type).toBe("one of");
    expect(shape.constraints).toEqual(['told apart by kind ("cat" for Cat, "dog" for Dog)']);
    expect(shape.variants?.map((variant) => variant.type)).toEqual(["object (Cat)", "object (Dog)"]);
  });

  it("opens each part of oneOf and of allOf as it does of anyOf", () => {
    expect(shapeOfAnswer({ oneOf: [{ type: "string" }, { type: "null" }] }).type).toBe("string or null");
    const all = shapeOfAnswer({ allOf: [ref("Cat"), ref("Dog")] }, { Cat: cat, Dog: dog });
    expect(all.type).toBe("all of");
    expect(all.variants).toHaveLength(2);
    expect(shapeOfAnswer({ allOf: [ref("Cat")], description: "One." }, { Cat: cat })).toMatchObject({
      type: "object (Cat)",
      description: "One.",
    });
  });
});

const tagged = (tags: unknown[], ids: string[] = []) => {
  const document = fixture();
  const entry = document.paths["/api/v1/notes"] as { get: Json };
  document.paths = Object.fromEntries(
    tags.map((list, index) => [
      `/api/v1/notes/${index}`,
      { get: { ...entry.get, tags: list, operationId: ids[index] ?? `op_${index}` } },
    ]),
  );
  return buildReference(document);
};

describe("an operation written another way", () => {
  it("stands under its first tag, and keeps the names of the others", () => {
    const reference = tagged([["b", "a"]]);
    expect(reference.tags.map((tag) => tag.name)).toEqual(["b"]);
    expect(reference.tags[0]!.operations[0]!.alsoTagged).toEqual(["a"]);
  });

  it("without a tag stands in a group of its own at the end", () => {
    const reference = tagged([[], ["zebra"], undefined]);
    expect(reference.tags.map((tag) => [tag.name, tag.slug, tag.operations.length])).toEqual([
      ["zebra", "zebra", 1],
      ["other operations", "other-operations", 2],
    ]);
  });

  it("gives every tag an address of its own, whatever its letters", () => {
    const reference = tagged([["Notes"], ["notes"], ["Заметки"], ["!"]]);
    const slugs = reference.tags.map((tag) => tag.slug);
    expect(new Set(slugs).size).toBe(4);
    for (const slug of slugs) expect(slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
  });

  it("gives every operation an anchor of its own, with or without an operation ID", () => {
    const reference = tagged(
      [["a"], ["a"], ["a"], ["a"]],
      ["list notes", "list notes", "list notes", undefined as unknown as string],
    );
    expect(operationsOf(reference).map((one) => one.id)).toEqual([
      "list-notes",
      "list-notes-2",
      "list-notes-3",
      "op_3",
    ]);
    const bare = only(fixture({ operation: { operationId: undefined } }));
    expect(bare.id).toBe("get-api-v1-notes");
  });

  it("shows a parameter in a cookie, and sends a required one in the example", () => {
    const operation = only(
      fixture({
        operation: {
          parameters: [{ in: "cookie", name: "region", required: true, schema: { type: "string" } }],
        },
      }),
    );
    expect(operation.parameters).toMatchObject([{ in: "cookie", name: "region", required: true }]);
    expect(operation.example).toContain('-b "region=$REGION"');
  });

  it("names every media type, with its schema, and says where no example is made", () => {
    const operation = only(
      fixture({
        method: "post",
        operation: {
          requestBody: {
            content: { "multipart/form-data": { schema: { type: "object" }, encoding: { a: {} } } },
          },
          responses: {
            "200": {
              description: "d",
              content: { "text/csv": {}, "application/json": { schema: { type: "string" } } },
            },
          },
        },
      }),
    );
    expect(operation.body!.contents).toMatchObject([
      { media: "multipart/form-data", shape: { type: "object" }, other: { encoding: { a: {} } } },
    ]);
    expect(operation.answers[0]!.contents.map((one) => [one.media, one.shape?.type])).toEqual([
      ["text/csv", undefined],
      ["application/json", "string"],
    ]);
    expect(operation.example).toContain(
      "-d '<no example is made for a body of multipart/form-data: see Request body>'",
    );
    expect(operation.example).not.toContain("Content-Type");
  });

  it("keeps a status that is no number", () => {
    const operation = only(
      fixture({
        operation: { responses: { default: { description: "Any" }, "4XX": { description: "No" } } },
      }),
    );
    expect(operation.answers.map((one) => one.status)).toEqual(["default"]);
    expect(operation.refusals.map((one) => one.status)).toEqual(["4XX"]);
  });

  it.each<[string, unknown]>([
    ["two schemes at once", [{ bearerAuth: [], apiKeyAuth: ["a"] }]],
    ["two schemes at once, the key's first", [{ apiKeyAuth: ["a"], bearerAuth: [] }]],
    ["another scheme beside the key's", [{ apiKeyAuth: ["a"] }, { oauth: [] }]],
    ["two requirements of a key", [{ apiKeyAuth: ["a"] }, { apiKeyAuth: ["b"] }]],
  ])("does not guess what a key needs from %s", (_case, security) => {
    const operation = only(fixture({ operation: { security } }));
    expect(operation.scopes).toBeUndefined();
    expect(operation.other).toEqual({ security });
  });

  it("keeps what it has no words for, at the place it stands", () => {
    const operation = only(
      fixture({
        operation: {
          callbacks: { a: {} },
          "x-team": "notes",
          parameters: [{ in: "query", name: "q", style: "form", schema: {} }, { $ref: "#/elsewhere" }],
          responses: {
            "200": {
              description: "d",
              links: { b: {} },
              headers: { A: { content: {} }, B: { $ref: "#/elsewhere" } },
            },
          },
        },
      }),
    );
    expect(operation.other).toEqual({
      callbacks: { a: {} },
      "x-team": "notes",
      parameters: [{ $ref: "#/elsewhere" }],
    });
    expect(operation.parameters).toMatchObject([{ name: "q", other: { style: "form" } }]);
    expect(operation.answers[0]!.other).toEqual({ links: { b: {} } });
    expect(operation.answers[0]!.headers).toMatchObject([
      { name: "A", other: { content: {} } },
      { name: "B", other: { $ref: "#/elsewhere" } },
    ]);
  });

  it("takes the parameters and the requirement that are written above it", () => {
    const document = fixture({ operation: { security: undefined } });
    const item = document.paths["/api/v1/notes"] as Json;
    item.parameters = [{ in: "query", name: "since", required: true, schema: { type: "string" } }];
    item.summary = "All notes";
    const reference = buildReference({ ...document, security: [{ apiKeyAuth: ["note:read"] }] });
    const [operation] = operationsOf(reference);
    expect(operation!.scopes).toEqual(["note:read"]);
    expect(operation!.parameters).toMatchObject([{ name: "since", required: true }]);
    expect(operation!.other).toEqual({ "path item": { summary: "All notes" } });
  });

  it("lets an operation say a parameter of its path its own way", () => {
    const since = { in: "query", name: "since", schema: { type: "string" } };
    const document = fixture({ operation: { parameters: [{ ...since, required: true }] } });
    (document.paths["/api/v1/notes"] as Json).parameters = [since];
    expect(only(document).parameters).toMatchObject([{ name: "since", required: true }]);
  });

  it("says how a key is sent when that is not as a bearer token", () => {
    const document = fixture();
    const scheme = { type: "http", scheme: "basic" };
    const components = { ...document.components, securitySchemes: { apiKeyAuth: scheme } };
    const reference = buildReference({ ...document, components });
    expect(reference.keyScheme).toEqual(scheme);
    expect(operationsOf(reference)[0]!.example).not.toContain("Bearer");
  });

  it("keeps what the document says beside its operations", () => {
    const document = fixture();
    const info = { ...document.info, contact: { name: "Team" } };
    const components = { ...document.components, parameters: { Page: {} } };
    const reference = buildReference({
      ...document,
      info,
      components,
      paths: { ...document.paths, "/api/v1/shared": { $ref: "#/components/pathItems/Shared" } },
      servers: [{ url: "/app" }],
      webhooks: {},
    });
    expect(reference.other).toEqual({
      info: { contact: { name: "Team" } },
      components: { parameters: { Page: {} } },
      paths: { "/api/v1/shared": { $ref: "#/components/pathItems/Shared" } },
      servers: [{ url: "/app" }],
      webhooks: {},
    });
  });

  it("does not guess how a key is sent when the document says it another way", () => {
    const document = fixture();
    const scheme = { type: "apiKey", in: "header", name: "X-Key" };
    const components = { ...document.components, securitySchemes: { apiKeyAuth: scheme } };
    const reference = buildReference({ ...document, components });
    expect(reference.keyScheme).toEqual(scheme);
    expect(operationsOf(reference)[0]!.example).not.toContain("Bearer");
    expect(operationsOf(reference)[0]!.example).toContain("-H '<the key: see Calling the API>'");
  });

  it("reads a document without the form of an error, or of an older version", () => {
    const document = fixture({ operation: { responses: answer({ type: "string", nullable: true }) } });
    const reference = buildReference({
      ...document,
      openapi: "3.0.3",
      components: { ...document.components, schemas: {} },
    });
    expect(reference.problem).toBeUndefined();
    expect(operationsOf(reference)[0]!.answers[0]!.contents[0]!.shape!.written).toContain("nullable");
  });
});

describe("the example of a body", () => {
  const example = (schema: Json, schemas: Record<string, Json> = {}) =>
    only(
      fixture({
        method: "post",
        operation: { requestBody: { required: true, content: json(schema) } },
        schemas,
      }),
    ).example;
  const cat = { type: "object", properties: { kind: { type: "string", const: "cat", default: "cat" } } };

  it.each<[string, Json]>([
    ["a tuple", { type: "array", prefixItems: [] }],
    [
      "a required field of an unknown kind",
      { type: "object", required: ["a"], properties: { a: { type: "date" } } },
    ],
    ["allOf of what are no objects", { allOf: [{ type: "string" }, { type: "string" }] }],
  ])("is not made for %s, and says so", (_case, schema) => {
    expect(example(schema)).toContain(
      "-H \"Content-Type: application/json\" \\\n  -d '<no example is made for this body: see Request body>'",
    );
  });

  it("joins the objects of allOf, and names the variant it chose of a union told apart", () => {
    const part = (name: string) => ({
      type: "object",
      required: [name],
      properties: { [name]: { type: "boolean" } },
    });
    expect(example({ allOf: [part("a"), part("b")] })).toContain(`-d '{"a":true,"b":true}'`);
    const size = { type: "integer" };
    const union = {
      oneOf: [ref("Cat"), ref("Dog")],
      discriminator: { propertyName: "kind", mapping: { cat: "#/components/schemas/Cat" } },
    };
    expect(
      example(union, { Cat: { ...cat, required: ["size"], properties: { size, ...cat.properties } } }),
    ).toContain(`-d '{"kind":"cat","size":1}'`);
  });
});

describe("a file that is no OpenAPI document", () => {
  it.each([null, "text", {}, { swagger: "2.0", paths: {} }, { openapi: "3.1.0", paths: [] }])(
    "stops the build: %j",
    (document) => {
      expect(() => buildReference(document)).toThrow(/no OpenAPI document/);
    },
  );
});
