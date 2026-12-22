/**
 * What the page says when the knowledge base cannot do something: what is wrong, then each setting that decides it,
 * by its name. `said` is the API's own sentence, which knows whether a model is missing or a provider refused the
 * server's key (both answer NOT_CONFIGURED).
 */
export function NotSetUp({ said, needs }: { said: string; needs: "embeddings" | "chat" }) {
  return (
    <p className="notice notice-warning" role="alert">
      {said} Whoever runs this app sets{" "}
      {needs === "embeddings" ? (
        <>
          <code>LLM_MODE=mock</code> for a local model that needs no key, or names a provider of embeddings
          with <code>LLM_EMBEDDING_PROVIDER</code> (<code>openai</code>, <code>gemini</code>,{" "}
          <code>mistral</code> or <code>openai_compatible</code>) and its key.
        </>
      ) : (
        <>
          <code>LLM_MODE</code> to <code>mock</code>, or to <code>sandbox</code> or <code>live</code> with{" "}
          <code>LLM_PROVIDER</code>, <code>LLM_API_KEY</code> and <code>LLM_MODEL</code>.
        </>
      )}
    </p>
  );
}
