// @vitest-environment node
import { readFileSync } from "node:fs";
import path from "node:path";

import { buildReference, type Operation, type Reference } from "./model";
// pack:template:start
// What only the test of this repository's own document walks.
import type { Content, Shape } from "./model";
// pack:template:end

/**
 * KEY-11: what the reference pages are built from. The committed document is read as it is, so an app that left packs out
 * is held to the same rules as the template, with other operations. Then documents made up here, for each construct the
 * page shows and for each it has no words for: that one is shown as the document writes it, never left out or guessed,
 * and no construct stops the build.
 */
type Json = Record<string, unknown>;

const contract = JSON.parse(
  readFileSync(path.resolve(import.meta.dirname, "../../../../../packages/contracts/openapi.json"), "utf8"),
) as { paths: Record<string, Record<string, { security?: Json[] }>> };

/** Every operation of the committed document that takes a key. */
const takingKeys = () =>
  Object.entries(contract.paths).flatMap(([route, item]) =>
    Object.entries(item).flatMap(([method, operation]) =>
      operation.security?.some((one) => "apiKeyAuth" in one) ? [`${method.toUpperCase()} ${route}`] : [],
    ),
  );

const operationsOf = (reference: Reference): Operation[] => reference.tags.flatMap((tag) => tag.operations);

describe("the committed document", () => {
  const reference = buildReference(contract);

  // A key is taken on a GET alone (KEY-02): an operation of another method that took one would fail this.
  it("lists each operation that takes a key once, and no other", () => {
    expect(takingKeys().length).toBeGreaterThan(0);
    expect(
      operationsOf(reference)
        .map((one) => `GET ${one.path}`)
        .sort(),
    ).toEqual(takingKeys().sort());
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
/** Every place where the page falls back on the document's own JSON. */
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
  shape(reference.problem, "Problem");
  shape(reference.validationProblem, "ValidationProblem");
  for (const tag of reference.tags) {
    if (tag.name === "other operations") say(tag.name, tag.operations.length);
    for (const operation of tag.operations) {
      const at = `GET ${operation.path}`;
      say(at, operation.other);
      say(at, operation.alsoTagged.length && operation.alsoTagged);
      for (const parameter of operation.parameters) {
        say(at, !["path", "query", "header"].includes(parameter.in) && `a parameter in ${parameter.in}`);
        say(at, parameter.other);
        shape(parameter.shape, `${at} ${parameter.name}`);
      }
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
  it("is shown in the page's words throughout", () => {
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
}: { operation?: Json; schemas?: Record<string, Json>; route?: string } = {}) {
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
        get: {
          tags: ["notes"],
          operationId: "list_notes",
          summary: "List Notes",
          description: "List the notes.",
          security: [{ bearerAuth: [] }, { apiKeyAuth: [] }],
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
  it("is shown with its parameters, its answers and what it refuses with", () => {
    const operation = only(
      fixture({
        route: "/api/v1/orgs/{org_id}/notes",
        operation: {
          deprecated: true,
          parameters: [
            { in: "path", name: "org_id", required: true, schema: { type: "string" } },
            {
              in: "header",
              name: "X-Since",
              required: false,
              description: "Since when.",
              schema: { type: "string" },
            },
          ],
          responses: {
            "200": {
              description: "Done",
              content: json({ type: "string" }),
              headers: { "X-Left": { description: "How many more.", schema: { type: "integer" } } },
            },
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
      path: "/api/v1/orgs/{org_id}/notes",
      context: "organization",
      deprecated: true,
    });
    expect(operation.parameters.map((one) => [one.in, one.name, one.required])).toEqual([
      ["path", "org_id", true],
      ["header", "X-Since", false],
    ]);
    expect(operation.answers.map((one) => one.status)).toEqual(["200"]);
    expect(operation.answers[0]!.headers).toEqual([
      expect.objectContaining({ name: "X-Left", description: "How many more." }),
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
    ["/api/v1/notes", "personal"],
    ["/api/v1/orgs/{org_id}/notes", "organization"],
  ])("at %s takes a key of the context %s", (route, context) => {
    expect(only(fixture({ route })).context).toBe(context);
  });

  it("is left out when it takes no key, or is no GET", () => {
    const document = fixture();
    document.paths["/api/v1/webhooks/clerk"] = {
      post: { security: [{ apiKeyAuth: [] }], requestBody: { content: { "text/csv": {} } } },
    };
    document.paths["/api/v1/health"] = { get: {}, parameters: [] };
    document.paths["/api/v1/me"] = { get: { security: [{ bearerAuth: [] }] } };
    expect(operationsOf(buildReference(document)).map((one) => one.path)).toEqual(["/api/v1/notes"]);
  });

  it("orders its tags by name, and in each the personal paths before the organization's", () => {
    const document = fixture();
    const entry = document.paths["/api/v1/notes"] as { get: Json };
    const op = (operationId: string, tag: string) => ({ get: { ...entry.get, operationId, tags: [tag] } });
    document.paths = {
      "/api/v1/orgs/{org_id}/notes": op("list_org_notes", "notes"),
      "/api/v1/projects": op("list_projects", "notes"),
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
      "/api/v1/projects",
      "/api/v1/orgs/{org_id}/notes",
    ]);
  });
});

describe("the curl example", () => {
  it("reads the key, the address and the path's values from variables", () => {
    const { example } = only(
      fixture({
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
      'curl "$APP_URL/api/v1/orgs/$ORG_ID/notes/$NOTE_ID" \\\n  -H "Authorization: Bearer $API_KEY"',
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
            { in: "cookie", name: "region", required: true, schema: { type: "string" } },
          ],
        },
      }),
    );
    expect(example).toBe(
      'curl "$APP_URL/api/v1/notes?since=$SINCE" \\\n  -H "Authorization: Bearer $API_KEY" \\\n  -H "X-Reason: $X_REASON" \\\n  -b "region=$REGION"',
    );
  });

  it("keeps a shell from reading a path's own characters", () => {
    const { example } = only(fixture({ route: '/api/v1/a"$b`c' }));
    expect(example).toContain('curl "$APP_URL/api/v1/a\\"\\$b\\`c"');
  });

  it("does not buffer a stream of events", () => {
    const { example } = only(
      fixture({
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
    expect(example).toContain("curl -N ");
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
    expect(bare.id).toBe("api-v1-notes");
  });

  it("names every media type of an answer, with its schema", () => {
    const operation = only(
      fixture({
        operation: {
          responses: {
            "200": {
              description: "d",
              content: { "text/csv": {}, "application/json": { schema: { type: "string" } } },
            },
          },
        },
      }),
    );
    expect(operation.answers[0]!.contents.map((one) => [one.media, one.shape?.type])).toEqual([
      ["text/csv", undefined],
      ["application/json", "string"],
    ]);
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

  it("keeps what it has no words for, at the place it stands", () => {
    const operation = only(
      fixture({
        operation: {
          callbacks: { a: {} },
          "x-team": "notes",
          requestBody: { content: {} },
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
      requestBody: { content: {} },
      parameters: [{ $ref: "#/elsewhere" }],
    });
    expect(operation.parameters).toMatchObject([{ name: "q", other: { style: "form" } }]);
    expect(operation.answers[0]!.other).toEqual({ links: { b: {} } });
    expect(operation.answers[0]!.headers).toMatchObject([
      { name: "A", other: { content: {} } },
      { name: "B", other: { $ref: "#/elsewhere" } },
    ]);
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

describe("a file that is no OpenAPI document", () => {
  it.each([null, "text", {}, { swagger: "2.0", paths: {} }, { openapi: "3.1.0", paths: [] }])(
    "stops the build: %j",
    (document) => {
      expect(() => buildReference(document)).toThrow(/no OpenAPI document/);
    },
  );
});
