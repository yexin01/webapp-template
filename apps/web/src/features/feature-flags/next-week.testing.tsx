// The `tsx hide` block of docs/features/feature-flags.md, kept here to be type-checked, linted and rendered:
// guide.test.tsx fails when the page's block and the code below differ.
"use client";

import { FlagGate, useFlag } from "@/features/feature-flags";

export function NextWeek() {
  const title = useFlag("projects.preview") ? "This week and next" : "This week";
  return (
    <section>
      <h2>{title}</h2>
      <FlagGate flag="projects.preview" fallback={<p>Nothing new yet.</p>}>
        <p>Next week: a board for your projects.</p>
      </FlagGate>
    </section>
  );
}
