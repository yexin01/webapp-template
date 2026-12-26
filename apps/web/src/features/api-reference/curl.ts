/**
 * An operation's `curl` example (KEY-11), made of the document: the address, the key and the path's values are shell
 * variables, and a JSON body holds the fields the operation requires (one of them when it requires none), each with a
 * value of its kind. It is a shape to fill in, not a request that would succeed. Where a body cannot be filled in, the
 * line that would hold it says so.
 */
import { component, isObject, type Json, shapeOf } from "./schema";

/** Deeper than any body of the API, so that a shape that holds itself ends. */
const DEPTH = 6;

/** The value of `name`'s discriminator that stands for `variant`, when the union is told apart by one. */
function toldBy(discriminator: unknown, variant: unknown): Json {
  if (!isObject(discriminator) || !isObject(variant)) return {};
  const mapping = isObject(discriminator.mapping) ? discriminator.mapping : {};
  const value = Object.keys(mapping).find((key) => mapping[key] === variant.$ref);
  return value === undefined ? {} : { [String(discriminator.propertyName)]: value };
}

/**
 * A value that reads as what `schema` asks for, named after the field where only a name helps. Throws where the page has
 * no words for the schema, since a value made up for it would be a guess.
 */
function sample(schema: unknown, name: string, schemas: Json, depth = 0): unknown {
  if (depth > DEPTH) return null;
  if (!isObject(schema) || shapeOf(schema, schemas).written !== undefined) throw new Error("no example");
  const next = (one: unknown, as = name) => sample(one, as, schemas, depth + 1);
  if ("$ref" in schema) return next(component(schema.$ref, schemas)[1]);
  if ("const" in schema) return schema.const;
  if (Array.isArray(schema.enum)) return schema.enum[0];
  const union = schema.anyOf ?? schema.oneOf;
  if (Array.isArray(union)) {
    const first = union.find((one) => !(isObject(one) && one.type === "null"));
    const made = next(first);
    return isObject(made) ? { ...toldBy(schema.discriminator, first), ...made } : made;
  }
  if (Array.isArray(schema.allOf)) {
    const parts = schema.allOf.map((one) => next(one));
    if (parts.length === 1) return parts[0];
    if (!parts.every(isObject)) throw new Error("no example");
    return Object.assign({}, ...parts) as Json;
  }
  switch (schema.type ?? (schema.properties ? "object" : undefined)) {
    case "string":
      if (schema.format === "uuid") return "00000000-0000-0000-0000-000000000000";
      if (schema.format === "date-time") return "2027-01-01T00:00:00Z";
      return `<${name}>`;
    case "integer":
    case "number": {
      const { minimum, maximum, exclusiveMinimum, exclusiveMaximum } = schema as Record<string, number>;
      let value = minimum ?? (exclusiveMinimum === undefined ? 1 : exclusiveMinimum + 1);
      if (maximum !== undefined && value > maximum) value = maximum;
      if (exclusiveMaximum !== undefined && value >= exclusiveMaximum) value = exclusiveMaximum - 1;
      return value;
    }
    case "boolean":
      return true;
    case "null":
      return null;
    case "array":
      return [next(schema.items ?? {})];
    case "object": {
      const properties = Object.entries((schema.properties ?? {}) as Json);
      const required = (schema.required ?? []) as string[];
      // With no required field, one of them: fields that are alternatives are all optional, and all at once are refused.
      const chosen = required.length
        ? properties.filter(([field]) => required.includes(field))
        : properties.slice(0, 1);
      return Object.fromEntries(chosen.map(([field, value]) => [field, next(value, field)]));
    }
    default:
      return `<${name}>`;
  }
}

const variable = (name: string) => `$${name.toUpperCase().replace(/[^A-Z0-9_]/g, "_")}`;
/** Inside double quotes a shell still reads these. */
const quoted = (text: string) => text.replace(/["\\$`]/g, "\\$&");

/** In single quotes a quote ends the word: it is written outside of them instead. */
const single = (text: string) => `'${text.replaceAll("'", "'\\''")}'`;

export type Call = {
  method: string;
  path: string;
  /** The parameters the operation cannot do without. */
  query: string[];
  headers: string[];
  cookies: string[];
  /** Of an operation that takes a body: the media type to send, and its schema. */
  body?: { media?: string | undefined; schema?: unknown };
  stream: boolean;
  /** Whether the document says that a key is sent as a bearer token. */
  bearer: boolean;
};

function bodyLines({ media, schema }: NonNullable<Call["body"]>, schemas: Json): string[] {
  if (!media || !/^application\/([\w.-]+\+)?json$/i.test(media)) {
    const what = media ? `a body of ${media}` : "this body";
    return [`-d ${single(`<no example is made for ${what}: see Request body>`)}`];
  }
  const type = `-H "Content-Type: ${quoted(media)}"`;
  try {
    return [type, `-d ${single(JSON.stringify(sample(schema, "body", schemas)))}`];
  } catch {
    return [type, `-d ${single("<no example is made for this body: see Request body>")}`];
  }
}

export function curlExample(call: Call, schemas: Json): string {
  const { method, path, query, headers, cookies, body, stream, bearer } = call;
  const route = path
    .split(/(\{[^}]*\})/)
    .map((part) => (part.startsWith("{") ? variable(part.slice(1, -1)) : quoted(part)))
    .join("");
  const search = query.length ? `?${query.map((name) => `${quoted(name)}=${variable(name)}`).join("&")}` : "";
  const flags = `${stream ? "-N " : ""}${method === "GET" ? "" : `-X ${method} `}`;
  const lines = [`curl ${flags}"$APP_URL${route}${search}"`];
  lines.push(bearer ? '-H "Authorization: Bearer $API_KEY"' : "-H '<the key: see Calling the API>'");
  lines.push(...headers.map((name) => `-H "${quoted(name)}: ${variable(name)}"`));
  lines.push(...cookies.map((name) => `-b "${quoted(name)}=${variable(name)}"`));
  if (body) lines.push(...bodyLines(body, schemas));
  return lines.join(" \\\n  ");
}
