"use client";

import { Fragment, useId, useRef, type Ref } from "react";

import type { Schemas } from "@/lib/api/client";
import { EmptyState } from "@/ui/state-views";

import styles from "./knowledge.module.css";
import { paragraphsOf } from "./paragraphs";

type Passage = Schemas["PassageOut"];

/**
 * The API's words for an answer that was cut before it had one (apps/api rag domain). The contract types the text as a
 * string, so apps/api/tests/unit/test_rag_page.py reads this line and fails if the two differ.
 */
const NO_ROOM = "The model ran out of room before it wrote an answer. A narrower question may fit.";

/** Whether there is no answer to speak of: the words that say so stand alone, with nothing beside them. */
export const ranOutOfRoom = ({ cut, text }: Schemas["AnswerOut"]) => cut && text === NO_ROOM;

/** The document a passage comes from, and its place in it: everything here was written by whoever wrote the document. */
const placeOf = ({ title, label }: Passage) => (label ? `${title} · ${label}` : title);

/** Documents the embedding model in use did not make the vectors of: they are not searched (RAG-06). */
function Reindex({ count }: { count: number }) {
  if (count === 0) return null;
  const documents = count === 1 ? "document was" : "documents were";
  return (
    <p className="notice notice-warning">
      {count} {documents} made with another embedding model and {count === 1 ? "is" : "are"} not searched
      until the job <code>reindex-knowledge</code> has run.
    </p>
  );
}

/**
 * An answer from the knowledge base. Its `[1]` are buttons that open the passage they name; a number that no citation
 * backs stays text. The model's words are React text: nothing in them is read as markup.
 */
export function AnswerView({ answer }: { answer: Schemas["AnswerOut"] }) {
  const words = useRef<HTMLDivElement>(null);
  // Where "Back to the answer" goes: the citation that opened the passage.
  const opener = useRef<HTMLButtonElement | null>(null);
  const sources = useRef(new Map<number, { details: HTMLDetailsElement; body: HTMLDivElement }>());

  if (!answer.found) {
    return (
      <>
        <EmptyState title="Nothing found">
          <p>{answer.text}</p>
        </EmptyState>
        <Reindex count={answer.waiting_for_reindex} />
      </>
    );
  }

  const passages = new Map(answer.citations.map((citation) => [citation.number, citation.passage]));

  function open(number: number, from: HTMLButtonElement) {
    const source = sources.current.get(number);
    if (!source) return;
    opener.current = from;
    source.details.open = true;
    source.body.focus();
  }

  function register(number: number) {
    return (details: HTMLDetailsElement | null) => {
      const body = details?.querySelector<HTMLDivElement>("div");
      if (details && body) sources.current.set(number, { details, body });
      return () => {
        sources.current.delete(number);
      };
    };
  }

  function back() {
    const target = opener.current?.isConnected ? opener.current : words.current;
    target?.focus();
  }

  return (
    <>
      <div ref={words} tabIndex={-1}>
        {paragraphsOf(answer.text, new Set(passages.keys())).map((pieces, at) => (
          <p key={at} className={styles.answer} dir="auto">
            {pieces.map((piece, index) => {
              if ("text" in piece) return <Fragment key={index}>{piece.text}</Fragment>;
              const passage = passages.get(piece.cite) as Passage;
              return (
                <button
                  key={index}
                  type="button"
                  // Its number and hidden words do not decide which way the paragraph around it reads.
                  dir="ltr"
                  className={styles.citation}
                  onClick={(event) => open(piece.cite, event.currentTarget)}
                >
                  {/* Named with words in the page, not aria-label: an error report would copy that attribute. */}
                  {/* The space stands outside the hidden word, so that the name keeps it. */}
                  <span className="visually-hidden">Source</span> [{piece.cite}]
                  <span className="visually-hidden">: {placeOf(passage)}</span>
                </button>
              );
            })}
          </p>
        ))}
      </div>
      {answer.cut && !ranOutOfRoom(answer) && (
        <p className="notice notice-warning">The answer was cut short: the model ran out of room.</p>
      )}
      {answer.citations.length === 0 && !ranOutOfRoom(answer) && (
        <p className="muted">This answer cites no passage. Check it with “Search only”.</p>
      )}
      {answer.citations.length > 0 && (
        <div className={styles.sources}>
          <h4>Sources</h4>
          <ul className="list">
            {answer.citations.map(({ number, passage }) => (
              <Source
                key={number}
                number={number}
                passage={passage}
                register={register(number)}
                onBack={back}
              />
            ))}
          </ul>
        </div>
      )}
      <Reindex count={answer.waiting_for_reindex} />
    </>
  );
}

function Source({
  number,
  passage,
  register,
  onBack,
}: {
  number: number;
  passage: Passage;
  register: Ref<HTMLDetailsElement>;
  onBack: () => void;
}) {
  const nameId = useId();
  return (
    <li className="list-item">
      <details ref={register}>
        <summary id={nameId} dir="auto">
          [{number}] {placeOf(passage)}
        </summary>
        <div tabIndex={-1} role="group" aria-labelledby={nameId}>
          <p className={styles.passage} dir="auto">
            {passage.text}
          </p>
          <button type="button" className="button button-small" onClick={onBack}>
            Back to the answer
          </button>
        </div>
      </details>
    </li>
  );
}

/** What a search without a model found, nearest first. */
export function PassageList({ results }: { results: Schemas["SearchOut"] }) {
  const { passages, waiting_for_reindex: waiting } = results;
  return (
    <>
      {passages.length === 0 ? (
        <EmptyState title="No passages found">
          <p>Try other words.</p>
        </EmptyState>
      ) : (
        <ol className="list">
          {passages.map((passage, at) => (
            <li key={`${passage.document_id}:${at}`} className="list-item">
              <article className={styles.passages}>
                <h4 dir="auto">{placeOf(passage)}</h4>
                <p className={styles.passage} dir="auto">
                  {passage.text}
                </p>
              </article>
            </li>
          ))}
        </ol>
      )}
      <Reindex count={waiting} />
    </>
  );
}
