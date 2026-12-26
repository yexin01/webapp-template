/**
 * An operation's `curl` example (KEY-13), made of the document: the address, the key and the path's values are shell
 * variables, and a body holds the fields the operation requires (one of them when it requires none), each with a value
 * of its kind. It is a shape to fill in, not a request that would succeed.
 */
import { isObject, type Json, resolve } from "./schema";

/** Deeper than any body of the API, so that a shape that holds itself ends. */
const DEPTH = 6;

/** A value that reads as what `schema` asks for, named after the field where only a name helps. */
function sample(schema: unknown, name: string, schemas: Json, depth = 0): unknown {
  if (!isObject(schema) || depth > DEPTH) return null;
  if ("$ref" in schema) return sample(resolve(schema.$ref, schemas, name)[1], name, schemas, depth + 1);
  if ("const" in schema) return schema.const;
  if (Array.isArray(schema.enum)) return schema.enum[0];
  if (Array.isArray(schema.anyOf)) {
    const other = schema.anyOf.find((one) => !(isObject(one) && one.type === "null"));
    return sample(other, name, schemas, depth + 1);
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
      return [sample(schema.items, name, schemas, depth + 1)];
    case "object": {
      const properties = Object.entries((schema.properties ?? {}) as Json);
      const required = (schema.required ?? []) as string[];
      // With no required field, one of them: fields that are alternatives are all optional, and all at once are refused.
      const chosen = required.length
        ? properties.filter(([field]) => required.includes(field))
        : properties.slice(0, 1);
      return Object.fromEntries(
        chosen.map(([field, value]) => [field, sample(value, field, schemas, depth + 1)]),
      );
    }
    default:
      return `<${name}>`;
  }
}

const variable = (name: string) => `$${name.toUpperCase().replace(/[^A-Z0-9_]/g, "_")}`;
/** Inside double quotes a shell still reads these. */
const quoted = (text: string) => text.replace(/["\\$`]/g, "\\$&");

export type Call = {
  method: string;
  path: string;
  /** The parameters the operation cannot do without. */
  query: string[];
  headers: string[];
  /** The schema of its JSON body. */
  body?: unknown;
  stream: boolean;
};

export function curlExample({ method, path, query, headers, body, stream }: Call, schemas: Json): string {
  const route = path
    .split(/(\{[^}]*\})/)
    .map((part) => (part.startsWith("{") ? variable(part.slice(1, -1)) : quoted(part)))
    .join("");
  const search = query.length ? `?${query.map((name) => `${quoted(name)}=${variable(name)}`).join("&")}` : "";
  const flags = `${stream ? "-N " : ""}${method === "GET" ? "" : `-X ${method} `}`;
  const lines = [`curl ${flags}"$APP_URL${route}${search}"`, '-H "Authorization: Bearer $API_KEY"'];
  lines.push(...headers.map((name) => `-H "${quoted(name)}: ${variable(name)}"`));
  if (body !== undefined) {
    const json = JSON.stringify(sample(body, "body", schemas));
    // In single quotes a quote ends the word: it is written outside of them instead.
    lines.push('-H "Content-Type: application/json"', `-d '${json.replaceAll("'", "'\\''")}'`);
  }
  return lines.join(" \\\n  ");
}
