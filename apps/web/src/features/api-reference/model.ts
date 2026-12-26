/**
 * The reference page's view of the OpenAPI document (KEY-11): each operation that takes an API key, grouped by tag, with
 * what it takes and answers. Only a `GET` takes a key (KEY-02), so only a `GET` is read. What the page has no words for
 * is kept as the document writes it (`other`, and a shape's `written`), so that nothing of an operation is left out or
 * guessed, and nothing in a document stops the build. Only a file that is no OpenAPI document does.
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
  path: string;
  summary: string;
  description: string;
  deprecated: boolean;
  /** Whose key: a key answers only the paths of the context it was made in (KEY-05). */
  context: "personal" | "organization";
  parameters: Parameter[];
  answers: Answer[];
  refusals: Answer[];
  example: string;
  /** Its tags after the first, under which it stands. */
  alsoTagged: string[];
};

export type Tag = { name: string; slug: string; operations: Operation[] };

export type Reference = {
  version: string;
  /** What the document says of the API as a whole. */
  description: string;
  tags: Tag[];
  problem?: Shape;
  validationProblem?: Shape;
};

/** The group of the operations without a tag. */
const UNTAGGED = "other operations";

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

/** Whether one of the requirements of an operation is an API key: the API writes it for a route that takes one. */
const takesKey = (security: unknown) =>
  Array.isArray(security) &&
  security.some((requirement) => isObject(requirement) && "apiKeyAuth" in requirement);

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

const isParameter = (one: unknown): one is Json =>
  isObject(one) && typeof one.name === "string" && typeof one.in === "string";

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

function operationOf(
  route: string,
  value: Json,
  schemas: Json,
  ids: Set<string>,
): [tag: string | undefined, Operation] {
  const [known, rest] = read(value, {
    tags: (tags) => Array.isArray(tags) && tags.every((tag) => typeof tag === "string" && tag !== ""),
    summary: isText,
    description: isText,
    operationId: isText,
    parameters: isList,
    responses: isObject,
    deprecated: isFlag,
    security: isList, // read by the caller, which lists an operation for it
  });
  const listed = (known.parameters ?? []) as unknown[];
  const unreadable = listed.filter((one) => !isParameter(one));
  if (unreadable.length) rest.parameters = unreadable;
  const parameters = listed.filter(isParameter).map((parameter) => parameterOf(parameter, schemas));

  const answers = Object.entries(object(known.responses)).map(([status, response]) =>
    answerOf(status, response, schemas),
  );
  const needed = (place: string) =>
    parameters.filter((parameter) => parameter.in === place && parameter.required).map(({ name }) => name);
  const [tag, ...alsoTagged] = (known.tags as string[] | undefined) ?? [];
  const id = unused((text(known.operationId) || slugOf(route)).replace(/[^\w.-]+/g, "-"), ids);

  return [
    tag,
    {
      id,
      path: route,
      summary: text(known.summary) || id,
      description: text(known.description),
      deprecated: known.deprecated === true,
      context: route.includes("/orgs/{org_id}") ? "organization" : "personal",
      parameters,
      answers: answers.filter((answer) => !refuses(answer.status)),
      refusals: answers.filter((answer) => refuses(answer.status)),
      example: curlExample({
        path: route,
        query: needed("query"),
        headers: needed("header"),
        cookies: needed("cookie"),
        stream: answers.some((answer) => answer.contents.some((one) => one.media === "text/event-stream")),
      }),
      alsoTagged,
      ...under("other", rest),
    },
  ];
}

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
/** A personal key's paths first, then an organization's; each by path. */
const order = (a: Operation, b: Operation) =>
  Number(a.context === "organization") - Number(b.context === "organization") || compare(a.path, b.path);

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
  const info = object(document.info);
  const schemas = object(object(document.components).schemas);
  const ids = new Set<string>();
  const found = Object.entries(object(document.paths)).flatMap(([route, item]) => {
    const get = object(item).get;
    return isObject(get) && takesKey(get.security) ? [operationOf(route, get, schemas, ids)] : [];
  });
  const form = (name: (typeof PROBLEMS)[number]) =>
    Object.hasOwn(schemas, name) ? shapeOf({ $ref: `#/components/schemas/${name}` }, schemas) : undefined;
  const problem = form("Problem");
  const validationProblem = form("ValidationProblem");

  return {
    version: text(info.version),
    description: text(info.description),
    tags: grouped(found),
    ...(problem ? { problem } : {}),
    ...(validationProblem ? { validationProblem } : {}),
  };
}
