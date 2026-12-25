#!/usr/bin/env node
// Fails when the OpenAPI document of /api/v1 changes in a way that breaks a client built from the old one.
// `pnpm contracts:check` only proves that the committed document matches the code, so a breaking change that is
// regenerated and committed passes it, and every client but the web app (compiled from the same commit) breaks.
//
// Policy: within /api/v1 a breaking change is allowed only when info.version raises its leading non-zero
// component (0.1.0 -> 0.2.0, 1.4.0 -> 2.0.0), so the bump is a deliberate act that a reviewer sees in the diff.
//
//   node scripts/check-contract-compat.mjs [--base <git revision>] [--base-file <path>] [--head-file <path>] [--require-base]
//
// The head is --head-file, else packages/contracts/openapi.json in the working tree. The base is --base-file,
// else that file at the git revision --base, else $CONTRACT_BASE (when not empty), else HEAD: locally HEAD
// catches a breaking change before it is committed, and CI can name the base of a pull request in CONTRACT_BASE.
// With --require-base (CI's form) the base must be named: in CI the working tree is HEAD, so the HEAD fallback
// would compare the document with itself and pass. Relative paths start at the repository root.
//
// Exit codes: 0 compatible, or breaking changes acknowledged by the version bump; 1 breaking changes without
// the bump, an invalid or lower info.version, an unreadable head document, or something this script has no rule
// for; 2 usage error (--require-base without a named base too); 3 no base document to compare with (1 with
// --require-base, so CI can insist on one).
//
// Each operation is compared (its inputs base within head, its outputs head within base, its security), and so
// are the security schemes, which clients are configured for, and the servers.
//
// Like apps/api/tests/openapi_contract.py, it refuses what it does not understand: a schema keyword without a
// rule here would otherwise pass unseen, so the run stops and says where.
import { spawnSync } from "node:child_process";
import { readFileSync, realpathSync } from "node:fs";
import path from "node:path";
import process from "node:process";
import { pathToFileURL } from "node:url";

const root = path.resolve(import.meta.dirname, "..");
const CONTRACT = "packages/contracts/openapi.json";

// What this script has a rule for. A key outside these sets stops the run.
const ANNOTATIONS = new Set(["title", "description", "default", "examples", "example", "deprecated", "readOnly", "writeOnly"]);
const SCHEMA_KEYWORDS = new Set([
  ...ANNOTATIONS,
  ...["$ref", "type", "properties", "required", "additionalProperties", "items", "enum", "const", "anyOf"],
  ...["format", "pattern", "minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minItems", "maxItems"],
]);
const OPERATION_KEYS = new Set(["tags", "summary", "description", "operationId", "parameters", "requestBody", "responses", "security", "deprecated"]);
const PARAMETER_KEYS = new Set(["name", "in", "required", "schema", "description", "deprecated", "example", "examples"]);
const REQUEST_BODY_KEYS = new Set(["description", "content", "required"]);
const RESPONSE_KEYS = new Set(["description", "content", "headers"]);
const HEADER_KEYS = new Set(["description", "required", "schema", "deprecated"]);
const MEDIA_TYPE_KEYS = new Set(["schema", "example", "examples"]);
const DOCUMENT_KEYS = new Set(["openapi", "info", "paths", "components", "security", "tags", "servers"]);
const COMPONENT_KEYS = new Set(["schemas", "securitySchemes"]);
// OAuth 2 flows have no rule here, so a scheme of type oauth2 (which needs them) stops the run.
const SECURITY_SCHEME_TYPES = new Set(["apiKey", "http", "mutualTLS", "openIdConnect"]);
const SECURITY_SCHEME_KEYS = new Set(["type", "description", "name", "in", "scheme", "bearerFormat", "openIdConnectUrl"]);
const PATH_ITEM_ANNOTATIONS = new Set(["summary", "description"]);
const METHODS = ["get", "put", "post", "delete", "options", "head", "patch", "trace"];
const JSON_TYPES = new Set(["string", "number", "integer", "boolean", "null", "array", "object"]);
const LOCATIONS = new Set(["path", "query", "header", "cookie"]);
const STATUS = /^(?:[1-5]\d\d|[1-5]XX|default)$/;
// The limits a value must stay above, and below.
const LOWER_BOUNDS = ["minLength", "minimum", "exclusiveMinimum", "minItems"];
const UPPER_BOUNDS = ["maxLength", "maximum", "exclusiveMaximum", "maxItems"];
const NUMBER_KEYWORDS = [...LOWER_BOUNDS, ...UPPER_BOUNDS];
const TEXT_KEYWORDS = ["format", "pattern"];

/** The document uses something this script has no rule for: teach it before trusting a pass. */
export class UnsupportedError extends Error {}

export class UsageError extends Error {}

const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const hasOwn = (object, key) => Object.hasOwn(object, key);
const plural = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;
const normalizePath = (route) => route.replace(/\{[^}]*\}/g, "{}");
const placeholders = (route) => [...route.matchAll(/\{([^}]*)\}/g)].map((match) => match[1]);
const propertyPath = (name) => (/^[A-Za-z_$][\w$]*$/.test(name) ? `.${name}` : `[${JSON.stringify(name)}]`);

/** A value for a message, cut short when it is long. */
function show(value) {
  const text = JSON.stringify(value) ?? String(value);
  return text.length > 60 ? `${text.slice(0, 57)}...` : text;
}

/** JSON with sorted keys, so that equal values print equal. */
function canonical(value) {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (!isObject(value)) return JSON.stringify(value);
  return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`;
}

const sameValue = (left, right) => canonical(left) === canonical(right);
const lacks = (values, value) => !values.some((other) => sameValue(other, value));
const listOf = (values) => values.map(show).join(", ");

// ---- Understanding a document ---------------------------------------------------------------------------------

/** What is in `document` that this script has no rule for, one line each; empty when it understands everything. */
function checkDocument(document, label) {
  const found = new Map();
  const refuse = (what, where) => {
    if (!found.has(what)) found.set(what, `${label}: ${where}: ${what}`);
  };
  const object = (value, what, where) => {
    if (isObject(value)) return true;
    refuse(`${what} is not an object`, where);
    return false;
  };
  const keys = (value, allowed, what, where) => {
    for (const key of Object.keys(value)) if (!allowed(key)) refuse(`${what} "${key}" is not understood`, where);
  };
  const among = (set) => (key) => set.has(key);
  if (!object(document, "the document", "$")) return [...found.values()];

  const checked = new Set();
  const schema = (node, where) => {
    if (!object(node, "a schema", where) || checked.has(node)) return;
    checked.add(node);
    if ("$ref" in node) {
      let target;
      try {
        target = dereference(node, document);
      } catch (error) {
        if (!(error instanceof UnsupportedError)) throw error;
        refuse(error.message, where);
        return;
      }
      for (const link of target.chain) {
        for (const key of Object.keys(link)) {
          if (key !== "$ref" && !ANNOTATIONS.has(key)) refuse(`schema keyword "${key}" next to $ref is not understood`, where);
        }
      }
      schema(target.node, where);
      return;
    }
    keys(node, among(SCHEMA_KEYWORDS), "schema keyword", where);
    if ("type" in node) {
      const types = [node.type].flat();
      if (!types.length || !types.every((type) => JSON_TYPES.has(type))) refuse(`schema type ${show(node.type)} is not understood`, where);
    }
    for (const key of TEXT_KEYWORDS) {
      if (key in node && typeof node[key] !== "string") refuse(`schema keyword "${key}" is not a string`, where);
    }
    for (const key of NUMBER_KEYWORDS) {
      if (key in node && !Number.isFinite(node[key])) refuse(`schema keyword "${key}" is not a number`, where);
    }
    if ("enum" in node && !Array.isArray(node.enum)) refuse('schema keyword "enum" is not a list', where);
    if ("required" in node && !(Array.isArray(node.required) && node.required.every((name) => typeof name === "string"))) {
      refuse('schema keyword "required" is not a list of names', where);
    }
    if ("properties" in node && object(node.properties, 'schema keyword "properties"', where)) {
      for (const [name, child] of Object.entries(node.properties)) schema(child, `${where}${propertyPath(name)}`);
    }
    if ("items" in node) schema(node.items, `${where}[]`);
    if ("additionalProperties" in node && typeof node.additionalProperties !== "boolean") {
      schema(node.additionalProperties, `${where}.*`);
    }
    if ("anyOf" in node) {
      if (!Array.isArray(node.anyOf) || node.anyOf.length === 0) {
        refuse('schema keyword "anyOf" is not a list of schemas', where);
      } else {
        for (const member of node.anyOf) schema(member, where);
        for (const key of Object.keys(node)) {
          if (key !== "anyOf" && !ANNOTATIONS.has(key)) refuse(`schema keyword "${key}" next to anyOf is not understood`, where);
        }
      }
    }
  };

  const content = (map, at) => {
    if (!object(map, "content", at)) return;
    for (const [media, entry] of Object.entries(map)) {
      if (!object(entry, `media type ${media}`, at)) continue;
      keys(entry, among(MEDIA_TYPE_KEYS), "media type key", at);
      if ("schema" in entry) schema(entry.schema, `${at} $`);
    }
  };

  const operation = (spec, at) => {
    if (!object(spec, "the operation", at)) return;
    keys(spec, (key) => OPERATION_KEYS.has(key) || key.startsWith("x-"), "operation key", at);
    if ("parameters" in spec) {
      if (!Array.isArray(spec.parameters)) refuse("parameters is not a list", at);
      else {
        const seen = new Set();
        for (const parameter of spec.parameters) {
          if (!object(parameter, "a parameter", at)) continue;
          keys(parameter, among(PARAMETER_KEYS), "parameter key", at);
          if (typeof parameter.name !== "string" || !LOCATIONS.has(parameter.in)) {
            refuse("a parameter needs a name and an in of path, query, header, or cookie", at);
            continue;
          }
          const id = `${parameter.in} ${parameter.name.toLowerCase()}`;
          if (seen.has(id)) refuse(`parameter ${parameter.in} ${parameter.name} is declared twice`, at);
          seen.add(id);
          if ("schema" in parameter) schema(parameter.schema, `${at}: parameter ${parameter.in} ${parameter.name}`);
        }
      }
    }
    if ("requestBody" in spec && object(spec.requestBody, "requestBody", at)) {
      keys(spec.requestBody, among(REQUEST_BODY_KEYS), "requestBody key", at);
      if ("content" in spec.requestBody) content(spec.requestBody.content, `${at}: request body`);
      else refuse("requestBody has no content", at);
    }
    if (!("responses" in spec)) refuse("the operation has no responses", at);
    else if (object(spec.responses, "responses", at)) {
      for (const [status, response] of Object.entries(spec.responses)) {
        const here = `${at}: response ${status}`;
        if (!STATUS.test(status)) refuse(`response status "${status}" is not understood`, at);
        if (!object(response, "a response", here)) continue;
        keys(response, among(RESPONSE_KEYS), "response key", here);
        if ("content" in response) content(response.content, here);
        if ("headers" in response && object(response.headers, "headers", here)) {
          for (const [name, header] of Object.entries(response.headers)) {
            if (!object(header, "a header", `${here} header ${name}`)) continue;
            keys(header, among(HEADER_KEYS), "header key", `${here} header ${name}`);
            if ("schema" in header) schema(header.schema, `${here} header ${name}`);
          }
        }
      }
    }
    if ("security" in spec) requirements(spec.security, at);
  };

  // A requirement names schemes of components.securitySchemes; one that names no scheme leaves its operation
  // with no defined way to authenticate, and the comparison of schemes would not see it.
  const requirements = (list, at) => {
    if (!Array.isArray(list) || !list.every(isObject)) {
      refuse("security is not a list of requirement objects", at);
      return;
    }
    const schemes = isObject(document.components) && isObject(document.components.securitySchemes) ? document.components.securitySchemes : {};
    for (const [name, scopes] of list.flatMap(Object.entries)) {
      if (!hasOwn(schemes, name)) refuse(`security requirement names ${show(name)}, which components.securitySchemes does not define`, at);
      if (!Array.isArray(scopes) || !scopes.every((scope) => typeof scope === "string")) {
        refuse(`the scopes of security requirement ${show(name)} are not a list of names`, at);
      }
    }
  };

  keys(document, among(DOCUMENT_KEYS), "top-level key", "$");
  if (typeof document.openapi !== "string" || !/^3\.1\.\d+$/.test(document.openapi)) {
    refuse(`openapi ${show(document.openapi)} is not understood (only 3.1.x is)`, "$");
  }
  if ("security" in document) requirements(document.security, "$");
  if (object(document.paths, "paths", "$")) {
    const normalized = new Map();
    for (const [route, item] of Object.entries(document.paths)) {
      if (!object(item, "a path item", route)) continue;
      keys(item, (key) => METHODS.includes(key) || PATH_ITEM_ANNOTATIONS.has(key), "path item key", route);
      const same = normalized.get(normalizePath(route));
      if (same !== undefined) refuse(`the paths ${show(same)} and ${show(route)} differ only in parameter names`, route);
      normalized.set(normalizePath(route), route);
      for (const method of METHODS) if (hasOwn(item, method)) operation(item[method], `${method.toUpperCase()} ${route}`);
    }
  }
  if ("components" in document && object(document.components, "components", "$")) {
    keys(document.components, among(COMPONENT_KEYS), "components key", "$");
    if ("schemas" in document.components && object(document.components.schemas, "components.schemas", "$")) {
      for (const [name, node] of Object.entries(document.components.schemas)) schema(node, `components.schemas.${name} $`);
    }
    if ("securitySchemes" in document.components && object(document.components.securitySchemes, "components.securitySchemes", "$")) {
      for (const [name, scheme] of Object.entries(document.components.securitySchemes)) {
        const at = `components.securitySchemes.${name}`;
        if (!object(scheme, "a security scheme", at)) continue;
        keys(scheme, (key) => SECURITY_SCHEME_KEYS.has(key) || key.startsWith("x-"), "security scheme key", at);
        if (!SECURITY_SCHEME_TYPES.has(scheme.type)) refuse(`security scheme type ${show(scheme.type)} is not understood`, at);
        for (const key of SECURITY_SCHEME_KEYS) {
          if (hasOwn(scheme, key) && typeof scheme[key] !== "string") refuse(`security scheme key "${key}" is not a string`, at);
        }
      }
    }
  }
  return [...found.values()];
}

// ---- References and alternatives -------------------------------------------------------------------------------

/** The value a local reference such as "#/components/schemas/Project" points at. */
function pointer(document, ref) {
  if (typeof ref !== "string" || !ref.startsWith("#/")) throw new UnsupportedError(`$ref ${show(ref)} is not a local reference (#/...)`);
  let node = document;
  for (const part of ref.slice(2).split("/")) {
    let key = part;
    try {
      key = decodeURIComponent(part);
    } catch {
      // Not percent-encoded after all: use it as written.
    }
    key = key.replaceAll("~1", "/").replaceAll("~0", "~");
    if (node === null || typeof node !== "object" || !hasOwn(node, key)) throw new UnsupportedError(`$ref ${show(ref)} does not resolve`);
    node = node[key];
  }
  return node;
}

/** Follows `$ref`s to the schema they end at, and finds the `default` nearest to where the schema is used. */
function dereference(schema, document) {
  const chain = [];
  let node = schema;
  while ("$ref" in node) {
    if (chain.includes(node)) throw new UnsupportedError(`$ref ${show(node.$ref)} leads back to itself`);
    chain.push(node);
    node = pointer(document, node.$ref);
    if (!isObject(node)) throw new UnsupportedError(`$ref ${show(chain.at(-1).$ref)} does not point at a schema`);
  }
  const owner = [...chain, node].find((link) => "default" in link);
  return { node, chain, hasDefault: owner !== undefined, defaultValue: owner?.default };
}

function valueIs(value, type) {
  switch (type) {
    case "null":
      return value === null;
    case "boolean":
      return typeof value === "boolean";
    case "string":
      return typeof value === "string";
    case "integer":
      return Number.isInteger(value);
    case "number":
      return typeof value === "number";
    case "array":
      return Array.isArray(value);
    default:
      return isObject(value);
  }
}

// The limits that constrain values of each type (OpenAPI gives numbers formats too, such as int64).
const NUMERIC_LIMITS = ["format", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"];
const LIMITS_OF = { string: ["format", "pattern", "minLength", "maxLength"], integer: NUMERIC_LIMITS, number: NUMERIC_LIMITS, array: ["minItems", "maxItems"] };

/** `node` as it applies to the values of one JSON type; null when nothing of that type is left. */
function restrict(node, type) {
  const copy = { ...node, type };
  // In ["string", "null"] with a format, the format limits the strings only: the null branch must not carry it.
  for (const key of [...TEXT_KEYWORDS, ...NUMBER_KEYWORDS]) if (!(LIMITS_OF[type] ?? []).includes(key)) delete copy[key];
  if ("const" in node && !valueIs(node.const, type)) return null;
  if ("enum" in node) {
    copy.enum = node.enum.filter((value) => valueIs(value, type));
    if (copy.enum.length === 0) return null;
  }
  return copy;
}

/**
 * What a schema accepts as alternatives of one type each: `anyOf` members and `type` lists are flattened.
 * `union` says which of the two an alternative came from, for the messages.
 */
function alternatives(node, document, expanding = new Set()) {
  const { node: target } = dereference(node, document);
  if (expanding.has(target)) return []; // A union that contains itself adds nothing.
  if (target.anyOf) {
    expanding.add(target);
    const found = target.anyOf.flatMap((member) => alternatives(member, document, expanding));
    expanding.delete(target);
    return found.map((alternative) => ({ ...alternative, union: "anyOf branch" }));
  }
  const types = target.type === undefined ? ["any"] : [target.type].flat();
  if (types.length === 1 && !Array.isArray(target.type)) return [{ type: types[0], node: target, union: "type" }];
  return types.flatMap((type) => {
    const restricted = restrict(target, type);
    return restricted ? [{ type, node: restricted, union: "type" }] : [];
  });
}

/** Whether every value of `type` is accepted by `into`. An integer is a number; "any" accepts everything. */
const fits = (type, into) => into === "any" || type === into || (type === "integer" && into === "number");

// ---- Comparing schemas -----------------------------------------------------------------------------------------
//
// A context says which way the comparison runs. In a request every value the base accepted must still be accepted
// by the head (base within head); in a response every value the head may send must have been described by the
// base (head within base). The rules differ, because a client breaks differently on each side.

const ANY = Object.freeze({});

function idOf(context, node) {
  if (!context.ids.has(node)) context.ids.set(node, context.ids.size);
  return context.ids.get(node);
}

function compareSchema(context, base, head, where) {
  const before = dereference(base, context.baseDocument);
  const after = dereference(head, context.headDocument);
  // The same pair compared further up means a recursive schema: what differs is reported where it was first met.
  const pair = `schema ${idOf(context, before.node)}:${idOf(context, after.node)}`;
  if (context.active.has(pair)) return;
  context.active.add(pair);
  try {
    compareDefaults(context, before, after, where);
    const request = context.mode === "request";
    const was = alternatives(before.node, context.baseDocument);
    const now = alternatives(after.node, context.headDocument);
    const [from, into] = request ? [was, now] : [now, was];
    for (const alternative of from) {
      const candidates = into.filter((other) => fits(alternative.type, other.type));
      if (candidates.length === 0) {
        context.emit.breaking(where, mismatch(request, alternative, from, into));
        continue;
      }
      const sides = (other) => (request ? [alternative.node, other.node] : [other.node, alternative.node]);
      const best = candidates.length === 1 ? candidates[0] : fewestBreaking(context, candidates, sides, where);
      // A union that leads back to the schema being compared would compare its branches once more, one level down.
      const [baseNode, headNode] = sides(best);
      const branch = `branch ${idOf(context, baseNode)}:${idOf(context, headNode)}`;
      if (context.active.has(branch)) continue;
      context.active.add(branch);
      try {
        compareBranch(context, baseNode, headNode, where);
      } finally {
        context.active.delete(branch);
      }
    }
  } finally {
    context.active.delete(pair);
  }
}

/** Of several alternatives that could take a value, the one it differs from least. */
function fewestBreaking(context, candidates, sides, where) {
  let best = candidates[0];
  let fewest = Infinity;
  for (const candidate of candidates) {
    let count = 0;
    const trial = { ...context, emit: { breaking: () => count++, notice() {} } };
    compareBranch(trial, ...sides(candidate), where);
    if (count < fewest) [best, fewest] = [candidate, count];
  }
  return best;
}

/** Why `alternative` has nothing to fit into: a null branch gone or added, a union that lost or gained one, a type change. */
function mismatch(request, alternative, from, into) {
  const others = into.map((other) => other.type).join(" | ") || "nothing";
  const union = from.length > 1;
  if (request) {
    if (union && alternative.type === "null") return "no longer accepts null (the null branch was removed)";
    return union ? `${alternative.union} removed: ${alternative.type}` : `type changed ${alternative.type} -> ${others}`;
  }
  if (union && alternative.type === "null") return "now nullable (a null branch was added)";
  return union ? `${alternative.union} added: ${alternative.type}` : `type changed ${others} -> ${alternative.type}`;
}

function compareDefaults(context, before, after, where) {
  if (before.hasDefault && after.hasDefault) {
    if (!sameValue(before.defaultValue, after.defaultValue)) {
      context.emit.notice(where, `default changed ${show(before.defaultValue)} -> ${show(after.defaultValue)}`);
    }
  } else if (after.hasDefault) context.emit.notice(where, `default added: ${show(after.defaultValue)}`);
  else if (before.hasDefault) context.emit.notice(where, `default removed (was ${show(before.defaultValue)})`);
}

/** Two alternatives of the same kind: their values, limits, properties and items. */
function compareBranch(context, base, head, where) {
  compareValues(context, base, head, where);
  if (context.mode === "request") compareLimits(context, base, head, where);
  else compareResponseLimits(context, base, head, where);
  compareObjects(context, base, head, where);
  if ("items" in base || "items" in head) compareSchema(context, base.items ?? ANY, head.items ?? ANY, `${where}[]`);
}

/** The values an `enum` or `const` limits a schema to, or null when it limits none. */
function allowedValues(node) {
  if (node.type === "null") return null; // null is the one value of its type: nothing is left to limit.
  const hasConst = "const" in node;
  if (!hasConst && !("enum" in node)) return null;
  const values = "enum" in node ? node.enum : [node.const];
  return hasConst ? values.filter((value) => sameValue(value, node.const)) : values;
}

function compareValues(context, base, head, where) {
  const { emit } = context;
  const was = allowedValues(base);
  const now = allowedValues(head);
  if (context.mode === "request") {
    if (!now) return;
    const removed = was ? was.filter((value) => lacks(now, value)) : now;
    if (was && removed.length === 0) return;
    if ("const" in head && "const" in base) emit.breaking(where, `const changed ${show(base.const)} -> ${show(head.const)}`);
    else if ("const" in head) emit.breaking(where, `const added: only ${show(head.const)} accepted`);
    else if (!was) emit.breaking(where, `enum added: only ${listOf(now)} accepted`);
    else emit.breaking(where, `enum value removed: ${listOf(removed)}`);
    return;
  }
  if (!was) return;
  if (!now) {
    emit.breaking(where, "const" in base ? "const removed" : "enum removed");
    return;
  }
  const added = now.filter((value) => lacks(was, value));
  if (added.length === 0) return;
  if ("const" in base) emit.breaking(where, `const changed ${show(base.const)} -> ${listOf(now)}`);
  else emit.notice(where, `enum value added: ${listOf(added)}`);
}

/** What a request may no longer carry: a format or pattern, a longer minimum, a shorter maximum. */
function compareLimits(context, base, head, where) {
  const { emit } = context;
  for (const key of LOWER_BOUNDS) {
    if (!(key in head)) continue;
    if (!(key in base)) emit.breaking(where, `${key} added: ${head[key]}`);
    else if (head[key] > base[key]) emit.breaking(where, `${key} raised ${base[key]} -> ${head[key]}`);
  }
  for (const key of UPPER_BOUNDS) {
    if (!(key in head)) continue;
    if (!(key in base)) emit.breaking(where, `${key} added: ${head[key]}`);
    else if (head[key] < base[key]) emit.breaking(where, `${key} lowered ${base[key]} -> ${head[key]}`);
  }
  for (const key of TEXT_KEYWORDS) {
    if (key in head && head[key] !== base[key]) emit.breaking(where, key in base ? `${key} changed ${base[key]} -> ${head[key]}` : `${key} added: ${head[key]}`);
  }
}

/**
 * What a response may now send that the base did not describe. A format gone or changed breaks a client that parses
 * the value by it (a generated client turns date-time into a date type). A widened limit breaks only a client that
 * validates what it receives, so it is worth a notice. A format or a limit added, or a limit tightened, sends less.
 */
function compareResponseLimits(context, base, head, where) {
  const { emit } = context;
  if ("format" in base && head.format !== base.format) {
    emit.breaking(where, "format" in head ? `format changed ${base.format} -> ${head.format}` : `format removed (was ${base.format})`);
  }
  if ("pattern" in base && head.pattern !== base.pattern) {
    emit.notice(where, "pattern" in head ? `pattern changed ${base.pattern} -> ${head.pattern}` : `pattern removed (was ${base.pattern})`);
  }
  for (const key of NUMBER_KEYWORDS) {
    if (!(key in base)) continue;
    const lower = LOWER_BOUNDS.includes(key);
    if (!(key in head)) emit.notice(where, `${key} removed (was ${base[key]})`);
    else if (lower ? head[key] < base[key] : head[key] > base[key]) {
      emit.notice(where, `${key} ${lower ? "lowered" : "raised"} ${base[key]} -> ${head[key]}`);
    }
  }
}

function compareObjects(context, base, head, where) {
  const { emit } = context;
  const request = context.mode === "request";
  const baseProperties = base.properties ?? {};
  const headProperties = head.properties ?? {};
  const baseRequired = new Set(base.required ?? []);
  const headRequired = new Set(head.required ?? []);
  for (const name of Object.keys(baseProperties)) {
    const at = `${where}${propertyPath(name)}`;
    if (hasOwn(headProperties, name)) {
      compareSchema(context, baseProperties[name], headProperties[name], at);
      if (!request && baseRequired.has(name) && !headRequired.has(name)) emit.breaking(at, "required property made optional");
    } else if (!request) {
      emit.breaking(at, "property removed");
    } else if (head.additionalProperties === false) {
      emit.breaking(at, "property removed from a closed object (additionalProperties: false)");
    } else if (isObject(head.additionalProperties)) {
      compareSchema(context, baseProperties[name], head.additionalProperties, at);
    }
  }
  if (request) {
    for (const name of headRequired) {
      if (baseRequired.has(name)) continue;
      emit.breaking(`${where}${propertyPath(name)}`, hasOwn(baseProperties, name) ? "property is now required" : "new required property");
    }
  }
  const was = base.additionalProperties;
  const now = head.additionalProperties;
  if (request) {
    if (now === false && was !== false) emit.breaking(where, "additionalProperties closed: extra properties are no longer accepted");
    else if (isObject(now) && was !== false) compareSchema(context, isObject(was) ? was : ANY, now, `${where}.*`);
  } else if (isObject(was) && now !== false) {
    compareSchema(context, was, isObject(now) ? now : ANY, `${where}.*`);
  }
}

// ---- Comparing operations --------------------------------------------------------------------------------------

function operationsOf(document) {
  const found = new Map();
  for (const [route, item] of Object.entries(document.paths)) {
    for (const method of METHODS) {
      if (hasOwn(item, method)) found.set(`${method.toUpperCase()} ${normalizePath(route)}`, { method: method.toUpperCase(), route, spec: item[method] });
    }
  }
  return found;
}

/** Which parameter of the other document a parameter is: path parameters by position, since they may be renamed. */
function parameterKey(parameter, route) {
  if (parameter.in === "path") {
    const index = placeholders(route).indexOf(parameter.name);
    return index < 0 ? `path ${parameter.name}` : `path #${index}`;
  }
  return `${parameter.in} ${parameter.in === "header" ? parameter.name.toLowerCase() : parameter.name}`;
}

const mediaLabel = (before, after, media) => (new Set([...Object.keys(before), ...Object.keys(after)]).size > 1 ? ` ${media}` : "");

function compareParameters(base, head, context) {
  const { emit } = context;
  const index = (operation) => new Map((operation.spec.parameters ?? []).map((parameter) => [parameterKey(parameter, operation.route), parameter]));
  const was = index(base);
  const now = index(head);
  placeholders(base.route).forEach((name, position) => {
    const renamed = placeholders(head.route)[position];
    if (name !== renamed) emit.notice(`parameter path ${renamed}`, `renamed from ${name}`);
  });
  for (const [key, parameter] of was) {
    const other = now.get(key);
    if (!other) {
      emit.notice(`parameter ${parameter.in} ${parameter.name}`, "removed");
      continue;
    }
    const where = `parameter ${other.in} ${other.name}`;
    if (parameter.required !== true && other.required === true) emit.breaking(where, "made required");
    compareSchema(context, parameter.schema ?? ANY, other.schema ?? ANY, where);
  }
  for (const [key, parameter] of now) {
    if (!was.has(key) && parameter.required === true) emit.breaking(`parameter ${parameter.in} ${parameter.name}`, "new required parameter");
  }
}

function compareRequestBody(base, head, context) {
  const { emit } = context;
  const was = base.spec.requestBody;
  const now = head.spec.requestBody;
  if (!was && now?.required === true) emit.breaking("request body", "added as required");
  if (!was || !now) {
    if (was) emit.notice("request body", "removed");
    return;
  }
  if (was.required !== true && now.required === true) emit.breaking("request body", "made required");
  for (const media of Object.keys(was.content)) {
    if (!hasOwn(now.content, media)) {
      emit.breaking("request body", `media type ${media} is no longer accepted`);
      continue;
    }
    const where = `request body${mediaLabel(was.content, now.content, media)} $`;
    compareSchema(context, was.content[media].schema ?? ANY, now.content[media].schema ?? ANY, where);
  }
}

function compareResponses(base, head, context) {
  const { emit } = context;
  const was = base.spec.responses;
  const now = head.spec.responses;
  for (const status of Object.keys(was)) {
    const where = `response ${status}`;
    const success = status.startsWith("2");
    if (!hasOwn(now, status)) {
      (success ? emit.breaking : emit.notice)(where, "removed");
      continue;
    }
    compareResponse(was[status], now[status], where, success, context);
  }
  for (const status of Object.keys(now)) if (!hasOwn(was, status)) emit.notice(`response ${status}`, "added");
}

/** A success response has to keep its body; an error response losing one is only worth a notice. */
function compareResponse(was, now, where, success, context) {
  const { emit } = context;
  const report = success ? emit.breaking : emit.notice;
  const before = was.content ?? {};
  const after = now.content ?? {};
  if (Object.keys(before).length > 0 && Object.keys(after).length === 0) report(where, "body removed");
  else {
    for (const media of Object.keys(before)) {
      if (!hasOwn(after, media)) {
        report(where, `media type ${media} removed`);
        continue;
      }
      compareSchema(context, before[media].schema ?? ANY, after[media].schema ?? ANY, `${where}${mediaLabel(before, after, media)} $`);
    }
  }
  // Header names are case-insensitive.
  const beforeHeaders = new Map(Object.entries(was.headers ?? {}).map(([name, header]) => [name.toLowerCase(), { name, header }]));
  const afterHeaders = new Map(Object.entries(now.headers ?? {}).map(([name, header]) => [name.toLowerCase(), { name, header }]));
  for (const [key, { name, header }] of beforeHeaders) {
    const at = `${where} header ${name}`;
    const other = afterHeaders.get(key)?.header;
    if (!other) {
      if (header.required === true) emit.breaking(at, "required header removed");
      else emit.notice(at, "optional header removed");
      continue;
    }
    if (header.required === true && other.required !== true) emit.breaking(at, "required header made optional");
    compareSchema(context, header.schema ?? ANY, other.schema ?? ANY, at);
  }
  for (const [key, { name }] of afterHeaders) {
    if (!beforeHeaders.has(key)) emit.notice(`${where} header ${name}`, "added");
  }
}

/** The security requirements an operation has: its own, else the document's. */
const securityOf = (spec, document) => (hasOwn(spec, "security") ? spec.security : (document.security ?? []));
const requiresAuth = (security) => security.length > 0 && security.every((requirement) => Object.keys(requirement).length > 0);
/** Whether what a client sends for the alternative `before` (its schemes, with their scopes) meets the alternative `after`. */
const meets = (before, after) => Object.entries(after).every(([name, scopes]) => hasOwn(before, name) && scopes.every((scope) => before[name].includes(scope)));
/** One alternative of a requirement, for a message: "apiKey + bearer", "oidc (read, write)". */
const credentials = (alternative) =>
  Object.entries(alternative)
    .map(([name, scopes]) => (scopes.length > 0 ? `${name} (${scopes.join(", ")})` : name))
    .sort()
    .join(" + ");

function compareSecurity(base, head, documents, emit) {
  const was = securityOf(base.spec, documents.base);
  const now = securityOf(head.spec, documents.head);
  // No client breaks when an operation opens up, but whoever reads the run should see it.
  if (requiresAuth(was) && !requiresAuth(now)) emit.notice("security", "removed: the operation no longer requires authentication");
  else if (!requiresAuth(was) && requiresAuth(now)) {
    const schemes = documents.base.components?.securitySchemes;
    if (isObject(schemes) && Object.keys(schemes).length > 0) emit.breaking("security", "added: the operation now requires authentication");
    else emit.notice("security", "added (the base declares no security schemes, so this documents what the API already did)");
  } else if (requiresAuth(was) && requiresAuth(now) && !sameValue(was, now)) {
    // A client still gets in when what it sends for one of the base's alternatives meets one of the head's.
    const stranded = was.filter((before) => !now.some((after) => meets(before, after)));
    for (const before of stranded) emit.breaking("security", `requirement changed: ${credentials(before)} is no longer enough`);
    if (stranded.length === 0) emit.notice("security", "requirement changed");
  }
}

/** "<field> changed a -> b", "<field> added: b" or "<field> removed (was a)". */
function change(field, before, after) {
  if (before === undefined) return `${field} added: ${show(after)}`;
  if (after === undefined) return `${field} removed (was ${show(before)})`;
  return `${field} changed ${show(before)} -> ${show(after)}`;
}

/** Whether a client sends a field of two schemes alike: the HTTP scheme, and the name of a header kept in a header, ignore case. */
function sameField(before, after, field) {
  const caseless = field === "scheme" || (field === "name" && before.in === "header" && after.in === "header");
  const [was, now] = [before[field], after[field]];
  return caseless && typeof was === "string" && typeof now === "string" ? was.toLowerCase() === now.toLowerCase() : was === now;
}

/**
 * A client is configured for a scheme: its type, the HTTP scheme, where an API key goes and under which name, the
 * OpenID Connect URL. A change to one breaks the client, and so does removing the scheme, since a generated client
 * names its credentials after it. A new scheme and a changed bearerFormat (a hint) are worth a notice.
 */
function compareSecuritySchemes(base, head, report) {
  const was = base.components?.securitySchemes ?? {};
  const now = head.components?.securitySchemes ?? {};
  for (const [name, before] of Object.entries(was)) {
    const label = `components.securitySchemes.${name}`;
    if (!hasOwn(now, name)) {
      report.breaking.add(`BREAKING ${label}: removed`);
      continue;
    }
    const after = now[name];
    // Another type has other fields: its type is the one change to report.
    if (before.type !== after.type) {
      report.breaking.add(`BREAKING ${label}: ${change("type", before.type, after.type)}`);
      continue;
    }
    for (const field of ["scheme", "in", "name", "openIdConnectUrl"]) {
      if (!sameField(before, after, field)) report.breaking.add(`BREAKING ${label}: ${change(field, before[field], after[field])}`);
    }
    if (before.bearerFormat !== after.bearerFormat) report.notices.add(`NOTICE ${label}: ${change("bearerFormat", before.bearerFormat, after.bearerFormat)}`);
  }
  for (const name of Object.keys(now)) {
    if (!hasOwn(was, name)) report.notices.add(`NOTICE components.securitySchemes.${name}: added`);
  }
}

function compareOperation(base, head, documents, report) {
  const label = `${head.method} ${head.route}`;
  const emit = {
    breaking: (where, what) => report.breaking.add(`BREAKING ${label}: ${where}: ${what}`),
    notice: (where, what) => report.notices.add(`NOTICE ${label}: ${where}: ${what}`),
  };
  const context = (mode) => ({ mode, baseDocument: documents.base, headDocument: documents.head, emit, active: new Set(), ids: new Map() });
  const request = context("request");
  const response = context("response");

  // Generated clients are named after the operationId.
  const was = base.spec.operationId;
  const now = head.spec.operationId;
  if (was !== undefined && was !== now) {
    emit.breaking("operation", now === undefined ? `operationId removed (was ${show(was)})` : `operationId changed ${show(was)} -> ${show(now)}`);
  }
  compareParameters(base, head, request);
  compareRequestBody(base, head, request);
  compareResponses(base, head, response);
  compareSecurity(base, head, documents, emit);
}

/**
 * Compares two parsed OpenAPI documents. `breaking` and `notices` are the output lines, each sorted and
 * without duplicates; the versions are info.version of each. Throws UnsupportedError for what it has no rule for.
 */
export function compareContracts(base, head) {
  const problems = [...checkDocument(base, "base document"), ...checkDocument(head, "head document")];
  if (problems.length > 0) {
    throw new UnsupportedError(`${problems.join("\n")}\nTeach scripts/check-contract-compat.mjs before trusting a pass.`);
  }
  const report = { breaking: new Set(), notices: new Set() };
  const baseOperations = operationsOf(base);
  const headOperations = operationsOf(head);
  for (const [key, before] of baseOperations) {
    const after = headOperations.get(key);
    if (after) compareOperation(before, after, { base, head }, report);
    else report.breaking.add(`BREAKING ${before.method} ${before.route}: operation: removed`);
  }
  for (const [key, after] of headOperations) {
    if (!baseOperations.has(key)) report.notices.add(`NOTICE ${after.method} ${after.route}: operation: added`);
  }
  compareSecuritySchemes(base, head, report);
  // Where the API is served: not its shape, but a generated client may take its default address from it.
  const [baseServers, headServers] = [base.servers ?? [], head.servers ?? []];
  if (!sameValue(baseServers, headServers)) report.notices.add(`NOTICE servers: changed ${show(baseServers)} -> ${show(headServers)}`);
  return {
    breaking: [...report.breaking].sort(),
    notices: [...report.notices].sort(),
    baseVersion: base.info?.version,
    headVersion: head.info?.version,
  };
}

// ---- The version rule ------------------------------------------------------------------------------------------

/** [major, minor, patch] as bigints from "MAJOR.MINOR.PATCH" (digits only), else null. */
function parseVersion(text) {
  const match = typeof text === "string" ? /^(\d+)\.(\d+)\.(\d+)$/.exec(text) : null;
  return match && match.slice(1).map(BigInt);
}

function compareVersions(left, right) {
  for (let index = 0; index < Math.min(left.length, right.length); index++) {
    if (left[index] !== right[index]) return left[index] < right[index] ? -1 : 1;
  }
  return 0;
}

/**
 * Whether the head version raises the base's leading non-zero component (0.1.0 -> 0.2.0, 1.4.0 -> 2.0.0, 0.0.3 -> 0.0.4),
 * which is what acknowledges a breaking change. `required` is the lowest head version that does; `error` says
 * why the two versions cannot be judged: one is not MAJOR.MINOR.PATCH, or the head is lower.
 */
export function judgeVersions(baseVersion, headVersion) {
  const base = parseVersion(baseVersion);
  const head = parseVersion(headVersion);
  const invalid = (which, version) =>
    version === undefined ? `the ${which} document has no info.version` : `the ${which} info.version ${show(version)} is not MAJOR.MINOR.PATCH (digits only)`;
  if (!base) return { error: invalid("base", baseVersion) };
  if (!head) return { error: invalid("head", headVersion) };
  if (compareVersions(head, base) < 0) return { error: `info.version went down (${baseVersion} -> ${headVersion})` };
  const leading = base.findIndex((part) => part !== 0n);
  const index = leading < 0 ? base.length - 1 : leading;
  const required = base.map((part, position) => (position < index ? part : position === index ? part + 1n : 0n)).join(".");
  return { acknowledged: compareVersions(head.slice(0, index + 1), base.slice(0, index + 1)) > 0, required };
}

// ---- The command line ------------------------------------------------------------------------------------------

const USAGE = `Usage: node scripts/check-contract-compat.mjs [options]
  --base <revision>   git revision to read the base document from (default: $CONTRACT_BASE when not empty, else HEAD)
  --base-file <path>  read the base document from a file instead of git
  --head-file <path>  the document to check (default: ${CONTRACT})
  --require-base      CI's form: the base must be named (--base, --base-file, or a non-empty CONTRACT_BASE; never the
                      HEAD fallback), and a missing base document is exit 1, not 3
Relative paths start at the repository root.
Exit: 0 compatible, 1 breaking change without a version bump or an invalid document, 2 usage, 3 no base document.`;

/** The options in `argv`; throws UsageError for an unknown one, a stray argument, or an option without its value. */
export function parseArguments(argv) {
  const options = { requireBase: false };
  const valued = { "--base": "base", "--base-file": "baseFile", "--head-file": "headFile" };
  for (let index = 0; index < argv.length; index++) {
    const argument = argv[index];
    if (argument === "--help" || argument === "-h") options.help = true;
    else if (argument === "--require-base") options.requireBase = true;
    else if (hasOwn(valued, argument)) {
      const value = argv[++index];
      if (!value || value.startsWith("-")) throw new UsageError(`${argument} needs a value`);
      options[valued[argument]] = value;
    } else throw new UsageError(`unknown option or argument ${argument}`);
  }
  return options;
}

/** The document in a JSON text, or why there is none. */
function parseDocument(text, name) {
  let document;
  try {
    document = JSON.parse(text);
  } catch (error) {
    return { reason: `${name} is not valid JSON (${error.message})` };
  }
  return isObject(document) ? { document } : { reason: `${name} is not a JSON object` };
}

function readFileDocument(given) {
  let text;
  try {
    text = readFileSync(path.resolve(root, given), "utf8");
  } catch (error) {
    return { reason: `${given} cannot be read (${error.code === "ENOENT" ? "no such file" : error.message})` };
  }
  return parseDocument(text, given);
}

function readGitDocument(revision) {
  const name = `${revision}:${CONTRACT}`;
  // A revision is an argument of git show: one that starts with a dash would be read as an option.
  if (revision.startsWith("-")) return { reason: `the revision ${show(revision)} starts with a dash` };
  const shown = spawnSync("git", ["show", name], { cwd: root, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  if (shown.error) return { reason: `git show ${name} could not run (${shown.error.message})` };
  if (shown.status !== 0) {
    const why = shown.stderr.split("\n")[0].replace(/^fatal: /, "").replace(/\.$/, "");
    return { reason: `git show ${name} failed (${why || `exit status ${shown.status}`})` };
  }
  return parseDocument(shown.stdout, name);
}

/** Whether the run passes, and the one line that says why, naming the base and both versions. */
function summarize(result, baseName) {
  const versions = `info.version ${result.baseVersion} -> ${result.headVersion}`;
  const verdict = judgeVersions(result.baseVersion, result.headVersion);
  if (verdict.error) return { ok: false, line: `FAIL against ${baseName}: ${verdict.error}.` };
  const notices = result.notices.length > 0 ? `; ${plural(result.notices.length, "notice")}` : "";
  const breaking = plural(result.breaking.length, "breaking change");
  if (result.breaking.length === 0) return { ok: true, line: `OK against ${baseName}: no breaking change (${versions})${notices}.` };
  if (verdict.acknowledged) {
    return { ok: true, line: `OK against ${baseName}: ${breaking}, acknowledged by the version bump (${versions})${notices}.` };
  }
  const advice = `Raise info.version's leading non-zero component (${result.baseVersion} -> ${verdict.required}), or keep the old contract.`;
  return { ok: false, line: `FAIL against ${baseName}: ${breaking} and no version bump (${versions}). ${advice}` };
}

export function main(argv = process.argv.slice(2), env = process.env) {
  let options;
  try {
    options = parseArguments(argv);
  } catch (error) {
    if (!(error instanceof UsageError)) throw error;
    console.error(`check-contract-compat: ${error.message}\n${USAGE}`);
    return 2;
  }
  if (options.help) {
    console.log(USAGE);
    return 0;
  }
  if (options.requireBase && !options.baseFile && !options.base && !env.CONTRACT_BASE) {
    console.error(
      "check-contract-compat: --require-base needs the base named: --base <revision>, --base-file <path>, or a non-empty " +
        `CONTRACT_BASE. It does not fall back to HEAD: where the working tree is HEAD, as in CI, that compares the document with itself.\n${USAGE}`,
    );
    return 2;
  }

  const head = readFileDocument(options.headFile ?? CONTRACT);
  if (head.reason) {
    console.error(`Cannot read the head document: ${head.reason}.`);
    return 1;
  }
  const revision = options.base ?? (env.CONTRACT_BASE || "HEAD");
  const baseName = options.baseFile ? `file ${options.baseFile}` : revision;
  const base = options.baseFile ? readFileDocument(options.baseFile) : readGitDocument(revision);
  if (base.reason) {
    console.error(`No base document to compare with: ${base.reason}.`);
    return options.requireBase ? 1 : 3;
  }

  let result;
  try {
    result = compareContracts(base.document, head.document);
  } catch (error) {
    if (!(error instanceof UnsupportedError)) throw error;
    console.error(error.message);
    return 1;
  }
  const summary = summarize(result, baseName);
  const print = summary.ok ? console.log : console.error;
  for (const line of [...result.breaking, ...result.notices, summary.line]) print(line);
  return summary.ok ? 0 : 1;
}

// Through realpath: a script reached by a symlinked path (/tmp on macOS) has an argv[1] that differs from import.meta.url.
function invokedDirectly() {
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (invokedDirectly()) process.exitCode = main();
