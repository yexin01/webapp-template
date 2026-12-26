"use client";

import Link from "next/link";
import { useId } from "react";

import type { Schemas } from "@/lib/api/client";
import { isAppPath } from "@/lib/app-path";

import styles from "./first-steps.module.css";

type Step = Schemas["FirstStepState"];

/** How many of the steps are done, said and drawn. */
export function Progress({ steps }: { steps: readonly Step[] }) {
  const done = steps.filter((step) => step.done).length;
  return (
    <>
      <p>
        {done} of {steps.length} done
      </p>
      <progress className={styles.progress} max={steps.length} value={done} aria-label="First steps done" />
    </>
  );
}

/** Each step a way to the page where it is taken, with whether it is done. */
export function StepList({ steps }: { steps: readonly Step[] }) {
  const id = useId();
  return (
    <ul className="list">
      {steps.map((step, index) => (
        <li key={step.key} className="list-item">
          <div>
            {isAppPath(step.path) ? (
              <Link href={step.path} aria-describedby={`${id}-state-${index}`}>
                {step.title}
              </Link>
            ) : (
              step.title
            )}
            <p className={`muted ${styles.about}`}>{step.description}</p>
          </div>
          <span className="badge" id={`${id}-state-${index}`}>
            {step.done ? "Done" : "To do"}
          </span>
        </li>
      ))}
    </ul>
  );
}
