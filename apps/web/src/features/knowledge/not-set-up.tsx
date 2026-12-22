const chatModel = (
  <>
    <code>LLM_MODE</code> to <code>mock</code>, or to <code>sandbox</code> or <code>live</code> with{" "}
    <code>LLM_PROVIDER</code>, <code>LLM_API_KEY</code> and <code>LLM_MODEL</code>
  </>
);
const embeddingModel = (
  <>
    <code>LLM_MODE=mock</code> for a local model that needs no key, or names a provider of embeddings with{" "}
    <code>LLM_EMBEDDING_PROVIDER</code> (<code>openai</code>, <code>gemini</code>, <code>mistral</code> or{" "}
    <code>openai_compatible</code>) and its key
  </>
);

/**
 * What the page says when the knowledge base cannot do something: what is wrong, then each setting that decides it,
 * by its name. `said` says what is wrong: the API's own sentence where a request was refused. A provider that refuses
 * the server's key or request gets the same answer for either model, so an answer that was refused names both.
 */
export function NotSetUp({ said, needs }: { said: string; needs: "embeddings" | "chat" | "either" }) {
  return (
    <p className="notice notice-warning" role="alert">
      {said} Whoever runs this app sets {needs === "embeddings" && <>{embeddingModel}.</>}
      {needs === "chat" && <>{chatModel}.</>}
      {needs === "either" && (
        <>
          {chatModel}, for the model that answers; for the one that searches, {embeddingModel}.
        </>
      )}
    </p>
  );
}
