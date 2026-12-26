/**
 * The committed OpenAPI document as the reference pages show it (KEY-13), read when the app is built. The document is
 * half a megabyte and stays on the server: `server-only` fails a build where a module of the browser imports this one.
 */
import "server-only";

import contract from "../../../../../packages/contracts/openapi.json";

import { buildReference } from "./model";

export const reference = buildReference(contract);
