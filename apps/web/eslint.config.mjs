import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

import { boundaryZones } from "./eslint.boundaries.mjs";
import { guardConfigs } from "./eslint.guards.mjs";

const config = [
  ...nextVitals,
  ...nextTs,
  {
    ignores: [
      ".next/**",
      "node_modules/**",
      "playwright-report/**",
      "test-results/**",
      "src/lib/api/schema.d.ts",
      "next-env.d.ts",
    ],
  },
  {
    rules: {
      // Layer boundaries for app/, features/, ui/, and lib/ (see eslint.boundaries.mjs).
      "import/no-restricted-paths": [
        "error",
        { basePath: import.meta.dirname, zones: boundaryZones(import.meta.dirname) },
      ],
      "@typescript-eslint/no-explicit-any": "error",
      "react/no-danger": "error",
    },
  },
  // FE-02, ENV-03, ENV-07, and OBS-03: the import and environment guards, with their exceptions for
  // server files and tests (see eslint.guards.mjs). Last, so their rule settings are the ones in force.
  ...guardConfigs(import.meta.dirname),
];

export default config;
