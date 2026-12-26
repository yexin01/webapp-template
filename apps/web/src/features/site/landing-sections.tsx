/**
 * The home page's sections about your product (SITE-01). Every line in square brackets is yours to write: in a renamed
 * project `pnpm check:placeholders` names this file while one is left.
 */
import styles from "./site.module.css";

const BENEFITS = [
  {
    title: "[Placeholder: your first benefit]",
    text: "[Placeholder: say in one sentence what a customer can do with it.]",
  },
  {
    title: "[Placeholder: your second benefit]",
    text: "[Placeholder: say what becomes easier or cheaper for them.]",
  },
  {
    title: "[Placeholder: your third benefit]",
    text: "[Placeholder: say why they can rely on it.]",
  },
];

const STEPS = [
  "[Placeholder: the first thing a new customer does.]",
  "[Placeholder: what happens next.]",
  "[Placeholder: what they have at the end.]",
];

const QUESTIONS = [
  {
    question: "[Placeholder: a question people ask before they sign up]",
    answer: "[Placeholder: its answer, in two or three sentences.]",
  },
  {
    question: "[Placeholder: another question people ask]",
    answer: "[Placeholder: its answer.]",
  },
];

export function LandingSections() {
  return (
    <>
      <section className={styles.section} aria-labelledby="site-benefits">
        <h2 id="site-benefits">What you get</h2>
        <ul className={styles.cards}>
          {BENEFITS.map(({ title, text }) => (
            <li key={title} className="card">
              <h3>{title}</h3>
              <p>{text}</p>
            </li>
          ))}
        </ul>
      </section>
      <section className={styles.section} aria-labelledby="site-steps">
        <h2 id="site-steps">How it works</h2>
        <ol>
          {STEPS.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </section>
      <section className={styles.section} aria-labelledby="site-questions">
        <h2 id="site-questions">Common questions</h2>
        <dl>
          {QUESTIONS.map(({ question, answer }) => (
            <div key={question}>
              <dt>{question}</dt>
              <dd>{answer}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}
