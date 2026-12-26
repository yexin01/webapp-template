/**
 * A value of the OpenAPI document as the reference page shows it (KEY-11). Every keyword the page knows is turned into
 * words or a nested list. A schema that holds anything else is shown as the JSON the document writes, where its shape
 * would stand: nothing of it is left out or guessed, and no schema stops the build.
 */
export type Json = Record<string, unknown>;

export type Shape = {
  /** "string", "integer", "array of string", "object (Project)", "\"PUT\"", "string or null", "schema"... */
  type: string;
  constraints: string[];
  description?: string;
  deprecated?: true;
  /** Of an object: its fields. */
  fields?: Field[];
  /** Of an array or a map: what it holds, when that has fields or words of its own. */
  items?: Shape;
  /** Of a union or an `allOf`: its parts (`null` is in `type` instead). */
  variants?: Shape[];
  /** Of a schema the page has no words for: the JSON the document writes. */
  written?: string;
};

export type Field = { name: string; required: boolean; shape: Shape };

export const isObject = (value: unknown): value is Json =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** Ends the reading of one schema, which is then shown as it is written (`shapeOf`). */
function must(condition: unknown): asserts condition {
  if (!condition) throw new Error("a schema the page has no words for");
}

/** The schema a `$ref` names, and its name. The page follows the document's schemas and no other component. */
export function component(reference: unknown, schemas: Json): [string, unknown] {
  const prefix = "#/components/schemas/";
  must(typeof reference === "string" && reference.startsWith(prefix));
  const name = reference.slice(prefix.length);
  must(Object.hasOwn(schemas, name));
  return [name, schemas[name]];
}

const TYPES = ["string", "integer", "number", "boolean", "object", "array", "null"];
/** What may be said beside a `$ref` or a combinator. */
const BESIDE = ["title", "description", "default", "deprecated"];
const COMBINATORS = ["anyOf", "oneOf", "allOf"] as const;
/** `title` is a label FastAPI makes of the field's name, which the page shows as it is. */
const KEYWORDS = [
  ...["type", "title", "description", "deprecated", "default", "enum", "const", "format", "pattern"],
  ...["minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"],
  ...["items", "minItems", "maxItems", "uniqueItems", "properties", "required", "additionalProperties"],
  "examples",
];
/** The keywords the page reads only as values of one kind. */
const KINDS = {
  string: ["description", "format", "pattern"],
  boolean: ["deprecated", "uniqueItems"],
  number: [
    ...["minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"],
    ...["minItems", "maxItems"],
  ],
};

const holdsOnly = (object: Json, keys: readonly string[]) =>
  must(Object.keys(object).every((key) => keys.includes(key)));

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
  Boolean(
    shape.fields || shape.items || shape.variants || shape.written || shape.description || shape.deprecated,
  );

function beside(schema: Json): Partial<Shape> {
  return {
    ...(typeof schema.description === "string" ? { description: schema.description } : {}),
    ...(schema.deprecated === true ? { deprecated: true } : {}),
  };
}

const defaultOf = (schema: Json) =>
  "default" in schema ? [`default ${JSON.stringify(schema.default)}`] : [];

/** "told apart by kind (\"cat\" for Cat, \"dog\" for Dog)" */
function toldApart(discriminator: unknown): string[] {
  if (discriminator === undefined) return [];
  must(isObject(discriminator) && typeof discriminator.propertyName === "string");
  holdsOnly(discriminator, ["propertyName", "mapping"]);
  const mapping = discriminator.mapping ?? {};
  must(isObject(mapping));
  const cases = Object.entries(mapping).map(
    ([value, target]) => `${JSON.stringify(value)} for ${String(target).split("/").pop()}`,
  );
  return [`told apart by ${discriminator.propertyName}${cases.length ? ` (${cases.join(", ")})` : ""}`];
}

/** `anyOf`, `oneOf` or `allOf`, the last of which asks for all of its parts at once. */
function combined(
  object: Json,
  key: (typeof COMBINATORS)[number],
  schemas: Json,
  open: readonly string[],
): Shape {
  holdsOnly(object, [key, ...BESIDE, ...(key === "oneOf" ? ["discriminator"] : [])]);
  const all = object[key];
  must(Array.isArray(all));
  const isNull = (one: unknown) => isObject(one) && one.type === "null" && Object.keys(one).length === 1;
  const parts = key === "allOf" ? all : all.filter((one) => !isNull(one));
  must(parts.length);
  const nullable = parts.length < all.length ? " or null" : "";
  const variants = parts.map((one) => shapeOf(one, schemas, open));
  const shape: Shape =
    variants.length === 1
      ? { ...variants[0]!, type: `${variants[0]!.type}${nullable}` }
      : { type: `${key === "allOf" ? "all of" : "one of"}${nullable}`, constraints: [], variants };
  return {
    ...shape,
    constraints: [...shape.constraints, ...toldApart(object.discriminator), ...defaultOf(object)],
    ...beside(object),
  };
}

function read(schema: unknown, schemas: Json, open: readonly string[]): Shape {
  must(isObject(schema));
  for (const [kind, keys] of Object.entries(KINDS)) {
    must(keys.every((key) => !(key in schema) || typeof schema[key] === kind));
  }

  if ("$ref" in schema) {
    holdsOnly(schema, ["$ref", ...BESIDE]);
    const [name, target] = component(schema.$ref, schemas);
    if (open.includes(name)) {
      const kind = isObject(target) && typeof target.type === "string" ? target.type : "value";
      return { type: `${kind} (${name})`, constraints: ["the same shape as above"], ...beside(schema) };
    }
    const shape = shapeOf(target, schemas, [...open, name]);
    return {
      ...shape,
      type: `${shape.type} (${name})`,
      constraints: [...shape.constraints, ...defaultOf(schema)],
      ...beside(schema),
    };
  }

  const combinator = COMBINATORS.find((key) => key in schema);
  if (combinator) return combined(schema, combinator, schemas, open);

  holdsOnly(schema, KEYWORDS);
  const type = schema.type ?? (schema.properties ? "object" : undefined);
  must(type === undefined || (typeof type === "string" && TYPES.includes(type)));
  must(type === "array" || !("items" in schema));
  must(type === "object" || !("properties" in schema || "additionalProperties" in schema));

  const constraints: string[] = [];
  if ("enum" in schema) {
    must(Array.isArray(schema.enum));
    constraints.push(`one of ${schema.enum.map((value) => JSON.stringify(value)).join(", ")}`);
  }
  constraints.push(...range(schema.minLength, schema.maxLength, "character"));
  constraints.push(...numberBounds(schema));
  constraints.push(...range(schema.minItems, schema.maxItems, "item"));
  if (schema.uniqueItems === true) constraints.push("no item twice");
  if (schema.pattern !== undefined) constraints.push(`matches ${schema.pattern as string}`);
  if ("examples" in schema) {
    must(Array.isArray(schema.examples));
    constraints.push(`for example ${schema.examples.map((value) => JSON.stringify(value)).join(", ")}`);
  }

  const shape: Shape = { type: (type as string | undefined) ?? "any value", constraints, ...beside(schema) };

  /** Adds what an array or a map holds, on this line or in a list below it. */
  function holding(inner: Shape, container: string) {
    shape.type = `${container} of ${inner.type}`;
    if (needsItsOwnLines(inner)) shape.items = inner;
    else shape.constraints.push(...inner.constraints.map((constraint) => `each ${constraint}`));
  }

  if ("items" in schema) holding(shapeOf(schema.items, schemas, open), "array");
  const others = schema.additionalProperties;
  const required = schema.required ?? [];
  must(Array.isArray(required));
  if (schema.properties !== undefined) {
    const properties = schema.properties;
    must(isObject(properties) && required.every((name) => Object.hasOwn(properties, name as string)));
    shape.fields = Object.entries(properties).map(([name, property]) => ({
      name,
      required: required.includes(name),
      shape: shapeOf(property, schemas, open),
    }));
  } else {
    must(!("required" in schema));
  }
  if (others === false) constraints.push("no other fields");
  else if (others === true) constraints.push("other fields allowed");
  else if (others !== undefined) {
    const value = shapeOf(others, schemas, open);
    if (shape.fields) {
      // Beside named fields there is room for the values' type and no more.
      must(!needsItsOwnLines(value) && !value.constraints.length);
      constraints.push(`other fields are ${value.type}`);
    } else holding(value, "object");
  }

  if ("const" in schema) shape.type = JSON.stringify(schema.const);
  if (schema.format !== undefined) shape.type = `${shape.type} (${schema.format as string})`;
  constraints.push(...defaultOf(schema));
  return shape;
}

/**
 * How `schema` is shown: in words, or as its JSON when it cannot be read. `open` names the components being shown around
 * it: one of them met again is named, not opened, so a shape that holds itself ends.
 */
export function shapeOf(schema: unknown, schemas: Json, open: readonly string[] = []): Shape {
  try {
    return read(schema, schemas, open);
  } catch {
    return { type: "schema", constraints: [], written: JSON.stringify(schema, null, 2) ?? "not written" };
  }
}
