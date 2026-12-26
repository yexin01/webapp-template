/**
 * The reference page's view of the OpenAPI document (KEY-11): each operation that takes a key, grouped by tag, with what
 * it needs, takes and answers. Everything here comes from the document. What the page has no words for is kept as the
 * document writes it (`other`, and a shape's `written`), so that nothing is left out or guessed, and nothing in a
 * document stops the build. Only a file that is no OpenAPI document does.
 */
import { curlExample } from "./curl";
import { isObject, type Json, type Shape, shapeOf } from "./schema";

export type { Field, Shape } from "./schema";

/** What the page has no words for, by the keys it stands under. */
type Rest = { other?: Json };

export type Parameter = Rest & {
  name: string;
  /** "path", "query", "header" or "cookie". */
  in: string;
  required: boolean;
  deprecated: boolean;
  description?: string;
  shape?: Shape;
};

export type Content = Rest & { media: string; shape?: Shape };

export type Header = Rest & { name: string; description?: string; shape?: Shape };

export type Answer = Rest & {
  /** As the document names it: "200", "4XX" or "default". */
  status: string;
  description: string;
  contents: Content[];
  /** A refusal in the form every error has, which the page shows once. */
  form?: "Problem" | "ValidationProblem";
  /** The code such a refusal always carries. */
  code?: string;
  headers: Header[];
};

export type Operation = Rest & {
  id: string;
  method: string;
  path: string;
  summary: string;
  description: string;
  deprecated: boolean;
  /**
   * What the requirement of a key names, which is nothing in the template's document: there the operation's description
   * names the permission. Absent when the requirement is written in a way the page does not read: `other.security` holds
   * it.
   */
  scopes?: string[];
  /** Whose key: a personal one, or one made for the organization that the path names. */
  context: "own" | "organization";
  parameters: Parameter[];
  body?: Rest & { required: boolean; description?: string; contents: Content[] };
  answers: Answer[];
  refusals: Answer[];
  example: string;
  /** Its tags after the first, under which it stands. */
  alsoTagged: string[];
};

export type Tag = { name: string; slug: string; operations: Operation[] };

export type Reference = Rest & {
  version: string;
  license?: string;
  /** What the document says of the API as a whole. */
  description: string;
  tags: Tag[];
  problem?: Shape;
  validationProblem?: Shape;
  /** What the `Idempotency-Key` header does, when every operation that describes it says the same. */
  idempotencyKey?: string;
  /** How a key is sent, as the document writes it, when that is not `Authorization: Bearer`. */
  keyScheme?: unknown;
};

export const IDEMPOTENCY_KEY = "Idempotency-Key";
/** The group of the operations without a tag. */
export const UNTAGGED = "other operations";

const METHODS = ["get", "put", "post", "delete", "patch", "head", "options", "trace"];
const SCHEMES = ["bearerAuth", "apiKeyAuth"];
const PROBLEMS = ["Problem", "ValidationProblem"] as const;

const isText = (value: unknown) => typeof value === "string";
const isFlag = (value: unknown) => typeof value === "boolean";
const isList = (value: unknown) => Array.isArray(value);
const isAnything = () => true;
const text = (value: unknown) => (typeof value === "string" ? value : "");
const object = (value: unknown): Json => (isObject(value) ? value : {});
/** `{ [key]: value }` when there is something in it. */
const under = <K extends string>(key: K, value: Json) =>
  Object.keys(value).length ? ({ [key]: value } as Record<K, Json>) : {};

/**
 * What of `value` the page reads, which is what `reads` names when it is of that kind, and the rest, which it shows as
 * it is written.
 */
function read(value: Json, reads: Record<string, (one: unknown) => boolean>): [known: Json, rest: Json] {
  const entries = Object.entries(value);
  const isRead = ([key, one]: [string, unknown]) => Object.hasOwn(reads, key) && reads[key]!(one);
  return [
    Object.fromEntries(entries.filter(isRead)),
    Object.fromEntries(entries.filter((entry) => !isRead(entry))),
  ];
}

/** `name`, or the first of `name-2`, `name-3`... that no one has taken. */
function unused(name: string, taken: Set<string>): string {
  let free = name;
  for (let next = 2; taken.has(free); next++) free = `${name}-${next}`;
  taken.add(free);
  return free;
}

const slugOf = (name: string) =>
  name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "");

const asksForKey = (security: unknown) =>
  Array.isArray(security) &&
  security.some((requirement) => isObject(requirement) && "apiKeyAuth" in requirement);

/**
 * The scopes of the one requirement of a key, when the requirements are written as the template's API writes them: each
 * names one scheme, a key's or a session's. Anything else is not guessed at.
 */
function scopesOf(security: unknown): string[] | undefined {
  if (!Array.isArray(security)) return undefined;
  const scopes: unknown[] = [];
  for (const requirement of security) {
    const [name, ...more] = Object.keys(object(requirement));
    if (name === undefined || more.length || !SCHEMES.includes(name)) return undefined;
    if (name === "apiKeyAuth") scopes.push((requirement as Json).apiKeyAuth);
  }
  const [only, ...others] = scopes;
  return !others.length && Array.isArray(only) && only.every(isText) ? (only as string[]) : undefined;
}

function contentsOf(value: unknown, schemas: Json): Content[] {
  return Object.entries(object(value)).map(([media, entry]) => {
    if (!isObject(entry)) return { media, other: { content: entry } };
    const [known, rest] = read(entry, { schema: isAnything });
    return {
      media,
      ...("schema" in known ? { shape: shapeOf(known.schema, schemas) } : {}),
      ...under("other", rest),
    };
  });
}

function parameterOf(value: Json, schemas: Json): Parameter {
  const [known, rest] = read(value, {
    name: isText,
    in: isText,
    required: isFlag,
    deprecated: isFlag,
    description: isText,
    schema: isAnything,
  });
  const shape = "schema" in known ? shapeOf(known.schema, schemas) : undefined;
  const description = (known.description as string | undefined) ?? shape?.description;
  // FastAPI says a parameter's description on its schema too: once is enough.
  if (shape && shape.description === description) delete shape.description;
  return {
    name: text(known.name),
    in: text(known.in),
    required: known.required === true,
    deprecated: known.deprecated === true,
    ...(description === undefined ? {} : { description }),
    ...(shape ? { shape } : {}),
    ...under("other", rest),
  };
}

function headerOf(name: string, value: unknown, schemas: Json): Header {
  if (!isObject(value)) return { name, other: { header: value } };
  const [known, rest] = read(value, { description: isText, required: isFlag, schema: isAnything });
  return {
    name,
    ...("description" in known ? { description: text(known.description) } : {}),
    ...("schema" in known ? { shape: shapeOf(known.schema, schemas) } : {}),
    ...under("other", rest),
  };
}

/** The name of the error form a refusal's body is, if it is one of the two that every error has and no more. */
function problemForm(content: unknown): Answer["form"] {
  const [entry, ...more] = Object.entries(object(content));
  if (!entry || more.length || entry[0] !== "application/problem+json") return undefined;
  const { schema, ...besideSchema } = object(entry[1]);
  const { $ref, ...besideRef } = object(schema);
  if (Object.keys(besideSchema).length || Object.keys(besideRef).length) return undefined;
  return PROBLEMS.find((name) => $ref === `#/components/schemas/${name}`);
}

const refuses = (status: string) => /^[45]/.test(status);

function answerOf(status: string, value: unknown, schemas: Json): Answer {
  if (!isObject(value)) {
    return { status, description: "", contents: [], headers: [], other: { response: value } };
  }
  const [known, rest] = read(value, { description: isText, content: isObject, headers: isObject });
  const form = refuses(status) ? problemForm(known.content) : undefined;
  const code = form ? object(object(object(schemas[form]).properties).code).const : undefined;
  return {
    status,
    description: text(known.description),
    contents: form ? [] : contentsOf(known.content, schemas),
    ...(form ? { form } : {}),
    ...(typeof code === "string" ? { code } : {}),
    headers: Object.entries(object(known.headers)).map(([name, header]) => headerOf(name, header, schemas)),
    ...under("other", rest),
  };
}

type Found = {
  route: string;
  method: string;
  value: Json;
  security: unknown;
  /** What the path item says beside its operations. */
  item: Json;
};

type Context = { schemas: Json; ids: Set<string>; bearer: boolean };

function operationOf(
  { route, method, value, security, item }: Found,
  { schemas, ids, bearer }: Context,
): [tag: string | undefined, Operation] {
  const [known, rest] = read(value, {
    tags: (tags) => Array.isArray(tags) && tags.every((tag) => typeof tag === "string" && tag !== ""),
    summary: isText,
    description: isText,
    operationId: isText,
    parameters: isList,
    requestBody: isObject,
    responses: isObject,
    deprecated: isFlag,
  });
  delete rest.security;
  const scopes = scopesOf(security);
  if (!scopes) rest.security = security;

  // The parameters written above the path's operations count for each, unless the operation says its own.
  const { parameters: shared, ...around } = item;
  const listed = [shared, known.parameters].flatMap((list) => (Array.isArray(list) ? list : []) as unknown[]);
  const readable = listed.filter(
    (one): one is Json => isObject(one) && typeof one.name === "string" && typeof one.in === "string",
  );
  const unreadable = listed.filter((one) => !(readable as unknown[]).includes(one));
  if (unreadable.length) rest.parameters = unreadable;
  const byPlace = new Map(readable.map((one) => [`${String(one.in)} ${String(one.name)}`, one]));
  const parameters = [...byPlace.values()].map((parameter) => parameterOf(parameter, schemas));
  if (Object.keys(around).length) rest["path item"] = around;

  let body: Operation["body"];
  if (known.requestBody !== undefined) {
    const [request, more] = read(object(known.requestBody), {
      content: isObject,
      required: isFlag,
      description: isText,
    });
    body = {
      required: request.required === true,
      ...("description" in request ? { description: text(request.description) } : {}),
      contents: contentsOf(request.content, schemas),
      ...under("other", more),
    };
  }
  const media = Object.entries(object(object(known.requestBody).content));
  const sent = media.find(([name]) => name === "application/json") ?? media[0];

  const answers = Object.entries(object(known.responses)).map(([status, response]) =>
    answerOf(status, response, schemas),
  );
  const needed = (place: string) =>
    parameters.filter((parameter) => parameter.in === place && parameter.required).map(({ name }) => name);
  const [tag, ...alsoTagged] = (known.tags as string[] | undefined) ?? [];
  const named = text(known.operationId) || `${method}-${slugOf(route)}`;
  const id = unused(named.replace(/[^\w.-]+/g, "-"), ids);

  return [
    tag,
    {
      id,
      method: method.toUpperCase(),
      path: route,
      summary: text(known.summary) || id,
      description: text(known.description),
      deprecated: known.deprecated === true,
      ...(scopes ? { scopes } : {}),
      // KEY-05: a key answers only the paths of the context it was made in.
      context: route.includes("/orgs/{org_id}") ? "organization" : "own",
      parameters,
      ...(body ? { body } : {}),
      answers: answers.filter((answer) => !refuses(answer.status)),
      refusals: answers.filter((answer) => refuses(answer.status)),
      example: curlExample(
        {
          method: method.toUpperCase(),
          path: route,
          query: needed("query"),
          headers: needed("header"),
          cookies: needed("cookie"),
          ...(body ? { body: { media: sent?.[0], schema: object(sent?.[1]).schema } } : {}),
          stream: answers.some((answer) => answer.contents.some((one) => one.media === "text/event-stream")),
          bearer,
        },
        schemas,
      ),
      alsoTagged,
      ...under("other", rest),
    },
  ];
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
/** A personal key's paths first, then an organization's; each by path, then in the order of METHODS. */
const order = (a: Operation, b: Operation) =>
  Number(a.context === "organization") - Number(b.context === "organization") ||
  compare(a.path, b.path) ||
  METHODS.indexOf(a.method.toLowerCase()) - METHODS.indexOf(b.method.toLowerCase());

/** The groups by name, and the one of the operations without a tag last. */
function grouped(found: [string | undefined, Operation][]): Tag[] {
  const byTag = new Map<string | undefined, Operation[]>();
  for (const [tag, operation] of found) byTag.set(tag, [...(byTag.get(tag) ?? []), operation]);
  const names = [...byTag.keys()].filter((name) => name !== undefined).sort(compare);
  const slugs = new Set<string>();
  return [...names, ...(byTag.has(undefined) ? [undefined] : [])].map((tag) => {
    const name = tag ?? UNTAGGED;
    // A name in other letters than these gives no address of its own.
    return { name, slug: unused(slugOf(name) || "group", slugs), operations: byTag.get(tag)!.sort(order) };
  });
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
  if (
    !isObject(document) ||
    typeof document.openapi !== "string" ||
    (document.paths !== undefined && !isObject(document.paths))
  ) {
    throw new Error(
      "The API reference cannot read packages/contracts/openapi.json: it is no OpenAPI document. " +
        "`pnpm contracts` writes it.",
    );
  }
  const [, beyond] = read(document, {
    openapi: isText,
    info: isObject,
    components: isObject,
    paths: isObject,
    security: isList,
  });
  const [info, moreInfo] = read(object(document.info), {
    title: isText,
    version: isText,
    description: isText,
    license: isObject,
  });
  const [license, moreLicense] = read(object(info.license), {
    name: isText,
    identifier: isText,
    url: isText,
  });
  const [components, moreComponents] = read(object(document.components), {
    schemas: isObject,
    securitySchemes: isObject,
  });
  const schemas = object(components.schemas);
  const scheme = object(components.securitySchemes).apiKeyAuth;
  const bearer = object(scheme).type === "http" && text(object(scheme).scheme).toLowerCase() === "bearer";

  const context: Context = { schemas, ids: new Set(), bearer };
  const found: [string | undefined, Operation][] = [];
  const elsewhere: Json = {};
  for (const [route, item] of Object.entries(object(document.paths))) {
    // A path written elsewhere, or as no object: what it takes cannot be told.
    if (!isObject(item) || "$ref" in item) {
      elsewhere[route] = item;
      continue;
    }
    const isOperation = ([key, value]: [string, unknown]) =>
      isObject(value) && (METHODS.includes(key) || "responses" in value);
    const beside = Object.fromEntries(Object.entries(item).filter((entry) => !isOperation(entry)));
    for (const [method, value] of Object.entries(item).filter(isOperation) as [string, Json][]) {
      const security = value.security ?? document.security;
      if (asksForKey(security)) {
        found.push(operationOf({ route, method, value, security, item: beside }, context));
      }
    }
  }

  const form = (name: (typeof PROBLEMS)[number]) =>
    Object.hasOwn(schemas, name) ? shapeOf({ $ref: `#/components/schemas/${name}` }, schemas) : undefined;
  const tags = grouped(found);
  const problem = form("Problem");
  const validationProblem = form("ValidationProblem");
  const idempotencyKey = sharedDescription(tags.flatMap((tag) => tag.operations));
  const name = text(license.name);
  const by = text(license.identifier) || text(license.url);
  const other = {
    ...beyond,
    ...under("info", { ...moreInfo, ...under("license", moreLicense) }),
    ...under("components", moreComponents),
    ...under("paths", elsewhere),
  };

  return {
    version: text(info.version),
    ...(name ? { license: by && by !== name ? `${name} (${by})` : name } : {}),
    description: text(info.description),
    tags,
    ...(problem ? { problem } : {}),
    ...(validationProblem ? { validationProblem } : {}),
    ...(idempotencyKey === undefined ? {} : { idempotencyKey }),
    ...(found.length && !bearer ? { keyScheme: scheme ?? "not declared" } : {}),
    ...under("other", other),
  };
}
