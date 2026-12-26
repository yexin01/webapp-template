/**
 * A value of the OpenAPI document as the reference page shows it (KEY-13). Every keyword the page knows is turned into
 * words or a nested list. A keyword it does not know is an error that names it and where it stands: `next build` and
 * model.test.ts fail on it, so that nothing of the document is left out in silence.
 */
export type Json = Record<string, unknown>;

export type Shape = {
  /** "string", "integer", "array of string", "object (Project)", "\"PUT\"", "string or null"... */
  type: string;
  constraints: string[];
  description?: string;
  deprecated?: true;
  /** Of an object: its fields. */
  fields?: Field[];
  /** Of an array or a map: what it holds, when that has fields or words of its own. */
  items?: Shape;
  /** Of a union: one of these (`null` is in `type` instead). */
  variants?: Shape[];
};

export type Field = { name: string; required: boolean; shape: Shape };

export function cannotShow(where: string, what: string): never {
  throw new Error(
    `The API reference cannot show ${what} (at ${where}). Teach features/api-reference to show it, or change the API.`,
  );
}

export const isObject = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export function asObject(value: unknown, where: string): Json {
  return isObject(value) ? value : cannotShow(where, `${JSON.stringify(value)} where an object belongs`);
}

/** `value` as an object that holds nothing but `keys`. */
export function only(value: unknown, keys: readonly string[], where: string): Json {
  const object = asObject(value, where);
  const unknown = Object.keys(object).filter((key) => !keys.includes(key));
  if (unknown.length) cannotShow(where, `"${unknown.join('", "')}"`);
  return object;
}

export function asString(value: unknown, where: string): string {
  return typeof value === "string" ? value : cannotShow(where, `${JSON.stringify(value)} where text belongs`);
}

/** The schema a `$ref` names, and its name. The page resolves the document's schemas and no other component. */
export function resolve(reference: unknown, schemas: Json, where: string): [string, Json] {
  const text = asString(reference, where);
  const name = text.startsWith("#/components/schemas/") ? text.slice("#/components/schemas/".length) : "";
  if (!name || !(name in schemas)) cannotShow(where, `the reference ${text}`);
  return [name, asObject(schemas[name], `${where} > ${name}`)];
}

const TYPES = ["string", "integer", "number", "boolean", "object", "array", "null"];
/** What may be said beside a `$ref`, over what the component says itself. */
const BESIDE_REF = ["$ref", "title", "description", "default", "deprecated"];
const BESIDE_UNION = ["anyOf", "title", "description", "default", "deprecated"];
/** `title` is a label FastAPI makes of the field's name, which the page shows as it is. */
const KEYWORDS = [
  ...["type", "title", "description", "deprecated", "default", "enum", "const", "format", "pattern"],
  ...["minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"],
  ...["items", "minItems", "maxItems", "uniqueItems", "properties", "required", "additionalProperties"],
];

const plural = (count: number, unit: string) => `${count} ${unit}${count === 1 ? "" : "s"}`;

/** "1 to 120 characters", "at most 3 items"... */
function range(low: unknown, high: unknown, unit: string): string[] {
  if (typeof low === "number" && typeof high === "number") {
    return [low === high ? `exactly ${plural(low, unit)}` : `${low} to ${plural(high, unit)}`];
  }
  if (typeof low === "number") return [`at least ${plural(low, unit)}`];
  if (typeof high === "number") return [`at most ${plural(high, unit)}`];
  return [];
}

function numberBounds(schema: Json): string[] {
  const { minimum, maximum, exclusiveMinimum, exclusiveMaximum, multipleOf } = schema;
  const bounds: string[] = [];
  if (typeof minimum === "number" && typeof maximum === "number") bounds.push(`${minimum} to ${maximum}`);
  else if (typeof minimum === "number") bounds.push(`at least ${minimum}`);
  else if (typeof maximum === "number") bounds.push(`at most ${maximum}`);
  if (typeof exclusiveMinimum === "number") bounds.push(`more than ${exclusiveMinimum}`);
  if (typeof exclusiveMaximum === "number") bounds.push(`less than ${exclusiveMaximum}`);
  if (typeof multipleOf === "number") bounds.push(`a multiple of ${multipleOf}`);
  return bounds;
}

/** Whether an item or a value needs a list of its own to be shown, or its words fit on the line of what holds it. */
const needsItsOwnLines = (shape: Shape) =>
  Boolean(shape.fields || shape.items || shape.variants || shape.description || shape.deprecated);

function beside(schema: Json): Partial<Shape> {
  return {
    ...(typeof schema.description === "string" ? { description: schema.description } : {}),
    ...(schema.deprecated === true ? { deprecated: true } : {}),
  };
}

const defaultOf = (schema: Json) =>
  "default" in schema ? [`default ${JSON.stringify(schema.default)}`] : [];

/**
 * How `schema` is shown. `open` names the components being shown around it: one of them met again is named, not opened,
 * so a shape that holds itself ends.
 */
export function shapeOf(schema: unknown, schemas: Json, where: string, open: readonly string[] = []): Shape {
  const object = asObject(schema, where);

  if ("$ref" in object) {
    only(object, BESIDE_REF, where);
    const [name, target] = resolve(object.$ref, schemas, where);
    if (open.includes(name)) {
      const kind = typeof target.type === "string" ? target.type : "value";
      return { type: `${kind} (${name})`, constraints: ["the same shape as above"], ...beside(object) };
    }
    const shape = shapeOf(target, schemas, `${where} > ${name}`, [...open, name]);
    return {
      ...shape,
      type: `${shape.type} (${name})`,
      constraints: [...shape.constraints, ...defaultOf(object)],
      ...beside(object),
    };
  }

  if ("anyOf" in object) {
    only(object, BESIDE_UNION, where);
    const all = Array.isArray(object.anyOf) ? object.anyOf : cannotShow(where, "an anyOf that is no list");
    const others = all.filter(
      (one) => !(isObject(one) && one.type === "null" && Object.keys(one).length === 1),
    );
    const nullable = others.length < all.length ? " or null" : "";
    const variants = others.map((one, index) => shapeOf(one, schemas, `${where} > anyOf ${index}`, open));
    const shape: Shape =
      variants.length === 1
        ? { ...variants[0]!, type: `${variants[0]!.type}${nullable}` }
        : { type: `one of${nullable}`, constraints: [], variants };
    return { ...shape, constraints: [...shape.constraints, ...defaultOf(object)], ...beside(object) };
  }

  only(object, KEYWORDS, where);
  const type = object.type ?? (object.properties ? "object" : undefined);
  if (type !== undefined && !(typeof type === "string" && TYPES.includes(type))) {
    cannotShow(where, `the type ${JSON.stringify(type)}`);
  }

  const constraints: string[] = [];
  if ("enum" in object) {
    const values = Array.isArray(object.enum) ? object.enum : cannotShow(where, "an enum that is no list");
    constraints.push(`one of ${values.map((value) => JSON.stringify(value)).join(", ")}`);
  }
  constraints.push(...range(object.minLength, object.maxLength, "character"));
  constraints.push(...numberBounds(object));
  constraints.push(...range(object.minItems, object.maxItems, "item"));
  if (object.uniqueItems === true) constraints.push("no item twice");
  if (typeof object.pattern === "string") constraints.push(`matches ${object.pattern}`);

  const shape: Shape = { type: (type as string | undefined) ?? "any value", constraints, ...beside(object) };

  /** Adds what an array or a map holds, on this line or in a list below it. */
  function holding(inner: Shape, container: string) {
    shape.type = `${container} of ${inner.type}`;
    if (needsItsOwnLines(inner)) shape.items = inner;
    else shape.constraints.push(...inner.constraints.map((constraint) => `each ${constraint}`));
  }

  if (type === "array" && "items" in object) {
    holding(shapeOf(object.items, schemas, `${where} > items`, open), "array");
  }
  const others = object.additionalProperties;
  if (object.properties !== undefined) {
    const required = Array.isArray(object.required) ? (object.required as string[]) : [];
    const properties = asObject(object.properties, where);
    const missing = required.filter((name) => !(name in properties));
    if (missing.length) cannotShow(where, `the required field "${missing.join('", "')}" without a schema`);
    shape.fields = Object.entries(properties).map(([name, property]) => ({
      name,
      required: required.includes(name),
      shape: shapeOf(property, schemas, `${where} > ${name}`, open),
    }));
  } else if (object.required !== undefined) {
    cannotShow(where, "required fields of an object that names none");
  }
  if (others === false) constraints.push("no other fields");
  else if (others === true) constraints.push("other fields allowed");
  else if (others !== undefined) {
    const value = shapeOf(others, schemas, `${where} > additionalProperties`, open);
    if (shape.fields) constraints.push(`other fields are ${value.type}`);
    else holding(value, "object");
  }

  if ("const" in object) shape.type = JSON.stringify(object.const);
  if (typeof object.format === "string") shape.type = `${shape.type} (${object.format})`;
  constraints.push(...defaultOf(object));
  return shape;
}
