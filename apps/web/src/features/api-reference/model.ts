/**
 * The reference page's view of the OpenAPI document (KEY-13): each operation that takes a key, grouped by tag, with what
 * it needs, takes and answers. Everything here comes from the document. What the page does not know how to show is an
 * error (schema.ts): the build and model.test.ts fail on it.
 */
import { curlExample } from "./curl";
import {
  asObject,
  asString,
  cannotShow,
  isObject,
  type Json,
  only,
  resolve,
  type Shape,
  shapeOf,
} from "./schema";

export type { Field, Shape } from "./schema";

export type Parameter = {
  name: string;
  in: "path" | "query" | "header";
  required: boolean;
  deprecated: boolean;
  description?: string;
  shape: Shape;
};

export type Header = { name: string; description?: string; shape?: Shape };

export type Answer = {
  status: number;
  description: string;
  media?: string;
  shape?: Shape;
  /** A refusal in the form every error has, which the page shows once. */
  form?: "Problem" | "ValidationProblem";
  /** The code such a refusal always carries. */
  code?: string;
  headers: Header[];
};

export type Operation = {
  id: string;
  method: string;
  path: string;
  summary: string;
  description: string;
  deprecated: boolean;
  scopes: string[];
  /** Whose key: a personal one, an organization's, or any (the operation names no scope). */
  context: "own" | "organization" | "any";
  parameters: Parameter[];
  body?: { required: boolean; description?: string; media: string; shape: Shape };
  answers: Answer[];
  refusals: Answer[];
  example: string;
};

export type Tag = { name: string; slug: string; operations: Operation[] };

export type Reference = {
  version: string;
  license?: string;
  /** What the document says of the API as a whole. */
  description: string;
  tags: Tag[];
  problem: Shape;
  validationProblem?: Shape;
  /** What the `Idempotency-Key` header does, when every operation that describes it says the same. */
  idempotencyKey?: string;
};

export const IDEMPOTENCY_KEY = "Idempotency-Key";

const METHODS = ["get", "put", "post", "delete", "patch", "head", "options", "trace"];
const SCHEMES = ["bearerAuth", "apiKeyAuth"];
const MEDIA = ["application/json", "application/problem+json", "text/event-stream"];
const PROBLEMS = ["Problem", "ValidationProblem"] as const;

const takesKeys = (operation: unknown) =>
  isObject(operation) &&
  Array.isArray(operation.security) &&
  operation.security.some((requirement) => isObject(requirement) && "apiKeyAuth" in requirement);

function scopesOf(security: unknown[], where: string): string[] {
  const requirements = security.map((requirement) => asObject(requirement, `${where} security`));
  for (const requirement of requirements) {
    const names = Object.keys(requirement);
    if (names.length !== 1) cannotShow(`${where} security`, `the requirement ${JSON.stringify(requirement)}`);
    if (!SCHEMES.includes(names[0]!)) cannotShow(`${where} security`, `the scheme "${names[0]}"`);
  }
  const keys = requirements.filter((requirement) => "apiKeyAuth" in requirement);
  if (keys.length !== 1) cannotShow(`${where} security`, "more than one requirement of a key");
  const scopes = keys[0]!.apiKeyAuth;
  return Array.isArray(scopes) ? scopes.map((scope) => asString(scope, `${where} security`)) : [];
}

function parameterOf(value: unknown, schemas: Json, where: string): Parameter {
  const parameter = only(value, ["name", "in", "required", "schema", "description", "deprecated"], where);
  const name = asString(parameter.name, where);
  const place = asString(parameter.in, where);
  if (place !== "path" && place !== "query" && place !== "header") {
    cannotShow(`${where} parameter ${name}`, `a parameter in ${place}`);
  }
  const shape = shapeOf(parameter.schema, schemas, `${where} parameter ${name}`);
  const description = typeof parameter.description === "string" ? parameter.description : shape.description;
  // FastAPI says a parameter's description on its schema too: once is enough.
  if (shape.description === description) delete shape.description;
  return {
    name,
    in: place,
    required: parameter.required === true,
    deprecated: parameter.deprecated === true,
    ...(description === undefined ? {} : { description }),
    shape,
  };
}

function content(value: unknown, where: string): [media: string, schema: unknown] | undefined {
  if (value === undefined) return undefined;
  const entries = Object.entries(asObject(value, where));
  if (entries.length !== 1) cannotShow(where, `${entries.length} media types`);
  const [media, entry] = entries[0]!;
  if (!MEDIA.includes(media)) cannotShow(where, `the media type ${media}`);
  return [media, only(entry, ["schema"], `${where} ${media}`).schema];
}

function headersOf(value: unknown, schemas: Json, where: string): Header[] {
  if (value === undefined) return [];
  return Object.entries(asObject(value, where)).map(([name, header]) => {
    const found = only(header, ["description", "required", "schema"], `${where} header ${name}`);
    return {
      name,
      ...(typeof found.description === "string" ? { description: found.description } : {}),
      ...(found.schema === undefined ? {} : { shape: shapeOf(found.schema, schemas, `${where} ${name}`) }),
    };
  });
}

/** The name of the error form a refusal's body is, if it is one of the two that every error has. */
function problemForm(media: string, schema: unknown): Answer["form"] {
  if (media !== "application/problem+json" || !isObject(schema) || Object.keys(schema).length !== 1)
    return undefined;
  return PROBLEMS.find((name) => schema.$ref === `#/components/schemas/${name}`);
}

function answerOf(status: string, value: unknown, schemas: Json, where: string): Answer {
  if (!/^[1-5]\d\d$/.test(status)) cannotShow(where, `the status "${status}"`);
  const at = `${where} ${status}`;
  const response = only(value, ["description", "content", "headers"], at);
  const answer: Answer = {
    status: Number(status),
    description: typeof response.description === "string" ? response.description : "",
    headers: headersOf(response.headers, schemas, at),
  };
  const body = content(response.content, at);
  if (!body) return answer;
  const [media, schema] = body;
  answer.media = media;
  const form = answer.status >= 400 ? problemForm(media, schema) : undefined;
  if (!form) return { ...answer, shape: shapeOf(schema, schemas, at) };
  const code = (schemas[form] as { properties?: { code?: { const?: unknown } } } | undefined)?.properties
    ?.code;
  return { ...answer, form, ...(typeof code?.const === "string" ? { code: code.const } : {}) };
}

function operationOf(route: string, method: string, value: unknown, schemas: Json): [tag: string, Operation] {
  const where = `${method.toUpperCase()} ${route}`;
  const operation = only(
    value,
    [
      "tags",
      "summary",
      "description",
      "operationId",
      "parameters",
      "requestBody",
      "responses",
      "security",
      "deprecated",
    ],
    where,
  );
  const id = asString(operation.operationId, `${where} operationId`);
  const tags = Array.isArray(operation.tags) ? operation.tags : [];
  if (tags.length !== 1) cannotShow(where, `an operation with ${tags.length} tags, not one tag`);
  const scopes = scopesOf(operation.security as unknown[], where);
  const parameters = (Array.isArray(operation.parameters) ? operation.parameters : []).map((parameter) =>
    parameterOf(parameter, schemas, where),
  );

  let body: Operation["body"];
  let bodySchema: unknown;
  if (operation.requestBody !== undefined) {
    const request = only(
      operation.requestBody,
      ["content", "required", "description"],
      `${where} requestBody`,
    );
    const found = content(request.content, `${where} requestBody`);
    if (!found) cannotShow(`${where} requestBody`, "a body with no content");
    if (found[0] !== "application/json") cannotShow(`${where} requestBody`, `a body of ${found[0]}`);
    bodySchema = found[1];
    body = {
      required: request.required === true,
      ...(typeof request.description === "string" ? { description: request.description } : {}),
      media: found[0],
      shape: shapeOf(bodySchema, schemas, `${where} requestBody`),
    };
  }

  const answers = Object.entries(asObject(operation.responses, `${where} responses`)).map(
    ([status, response]) => answerOf(status, response, schemas, where),
  );
  const needed = (place: Parameter["in"]) =>
    parameters.filter((parameter) => parameter.in === place && parameter.required).map(({ name }) => name);

  return [
    asString(tags[0], `${where} tags`),
    {
      id,
      method: method.toUpperCase(),
      path: route,
      summary: typeof operation.summary === "string" ? operation.summary : id,
      description: typeof operation.description === "string" ? operation.description : "",
      deprecated: operation.deprecated === true,
      scopes,
      // KEY-05: a key works on the paths of the context it was made for; one scope-less operation takes any key.
      context: route.includes("/orgs/{org_id}") ? "organization" : scopes.length ? "own" : "any",
      parameters,
      ...(body ? { body } : {}),
      answers: answers.filter((answer) => answer.status < 400),
      refusals: answers.filter((answer) => answer.status >= 400),
      example: curlExample(
        {
          method: method.toUpperCase(),
          path: route,
          query: needed("query"),
          headers: needed("header"),
          body: bodySchema,
          stream: answers.some((answer) => answer.media === "text/event-stream"),
        },
        schemas,
      ),
    },
  ];
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
/** A personal key's paths first, then an organization's; each by path, then in the order of METHODS. */
const order = (a: Operation, b: Operation) =>
  Number(a.context === "organization") - Number(b.context === "organization") ||
  compare(a.path, b.path) ||
  METHODS.indexOf(a.method.toLowerCase()) - METHODS.indexOf(b.method.toLowerCase());

const slugOf = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");

function grouped(found: [string, Operation][]): Tag[] {
  const tags = new Map<string, Tag>();
  for (const [name, operation] of found) {
    const slug = slugOf(name);
    if (!slug) cannotShow(operation.path, `the tag "${name}", which gives no address`);
    const tag = tags.get(slug) ?? { name, slug, operations: [] };
    if (tag.name !== name) cannotShow(operation.path, `the tags "${tag.name}" and "${name}" at one address`);
    tags.set(slug, tag);
    tag.operations.push(operation);
  }
  return [...tags.values()]
    .sort((a, b) => compare(a.name, b.name))
    .map((tag) => ({ ...tag, operations: tag.operations.sort(order) }));
}

/** What the header does, if every operation that describes it says the same. */
function sharedDescription(operations: Operation[]): string | undefined {
  const said = new Set(
    operations.flatMap((operation) =>
      operation.parameters.flatMap((one) =>
        one.name === IDEMPOTENCY_KEY && one.description !== undefined ? [one.description] : [],
      ),
    ),
  );
  return said.size === 1 ? [...said][0] : undefined;
}

export function buildReference(document: unknown): Reference {
  const root = only(document, ["openapi", "info", "components", "paths"], "the document");
  const openapi = asString(root.openapi, "openapi");
  if (!openapi.startsWith("3.1")) cannotShow("openapi", `version ${openapi} of OpenAPI`);
  const info = only(root.info, ["title", "description", "version", "license"], "info");
  const license =
    info.license === undefined
      ? undefined
      : only(info.license, ["name", "identifier", "url"], "info.license");
  const components = only(root.components, ["schemas", "securitySchemes"], "components");
  const schemas = asObject(components.schemas, "components.schemas");

  const found: [string, Operation][] = [];
  const ids = new Set<string>();
  for (const [route, item] of Object.entries(asObject(root.paths, "paths"))) {
    const operations = asObject(item, route);
    if (!Object.values(operations).some(takesKeys)) continue;
    only(operations, METHODS, route);
    for (const [method, value] of Object.entries(operations)) {
      if (!takesKeys(value)) continue;
      const [tag, operation] = operationOf(route, method, value, schemas);
      if (ids.has(operation.id)) cannotShow(route, `the operationId "${operation.id}" a second time`);
      ids.add(operation.id);
      found.push([tag, operation]);
    }
  }

  if (found.length) {
    const schemes = asObject(components.securitySchemes, "components.securitySchemes");
    const scheme = only(schemes.apiKeyAuth, ["type", "scheme", "description", "bearerFormat"], "apiKeyAuth");
    // What the page says of the header: `Authorization: Bearer <key>`.
    if (scheme.type !== "http" || scheme.scheme !== "bearer") {
      cannotShow("components.securitySchemes.apiKeyAuth", `a key sent as ${JSON.stringify(scheme)}`);
    }
  }

  const form = (name: (typeof PROBLEMS)[number]) =>
    shapeOf({ $ref: `#/components/schemas/${name}` }, schemas, name);
  const tags = grouped(found);
  const idempotencyKey = sharedDescription(tags.flatMap((tag) => tag.operations));
  if (!("Problem" in schemas)) resolve("#/components/schemas/Problem", schemas, "the form of an error");

  return {
    version: asString(info.version, "info.version"),
    ...(typeof license?.name === "string" ? { license: license.name } : {}),
    description: typeof info.description === "string" ? info.description : "",
    tags,
    problem: form("Problem"),
    ...("ValidationProblem" in schemas ? { validationProblem: form("ValidationProblem") } : {}),
    ...(idempotencyKey === undefined ? {} : { idempotencyKey }),
  };
}
