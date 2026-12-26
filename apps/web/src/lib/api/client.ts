import createClient, { type Client } from "openapi-fetch";

import { publicEnv } from "../env"; // pack:stripe
import { eventStream, readAnswer, type AnswerEnd, type AssistantEvent } from "./assistant-stream"; // pack:assistant
import { PROVIDER_TIMEOUT_MS, REQUEST_TIMEOUT_MS } from "./deadlines";
import { ApiError } from "./errors";
import { csvBody, rowFile } from "./row-files"; // pack:import-export
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
/** `skipCache` asks Clerk for a new token from its Frontend API instead of the cached one. */
export type TokenGetter = (options?: { skipCache?: boolean }) => Promise<string | null>;

/** The typed client generated from the OpenAPI contract. Paths include the `/api/v1` prefix. */
export type ApiFetchClient = Client<paths>;

type Settled<D> = { data?: D; error?: unknown; response: Response };

export { PROVIDER_TIMEOUT_MS, REQUEST_TIMEOUT_MS } from "./deadlines";

export type ApiClientOptions = { timeoutMs?: number; providerTimeoutMs?: number };

/**
 * What a read accepts last. A caller that no longer wants the answer (a superseded or unmounted screen)
 * aborts it: the request stops, and the call rejects with the abort, not as a TIMEOUT.
 */
export type ReadOptions = { signal?: AbortSignal };

/** Only the signal reaches the request, so a caller cannot replace its fetch, headers, or base URL. */
const readInit = (readOptions?: ReadOptions): ReadOptions =>
  readOptions?.signal ? { signal: readOptions.signal } : {};

/** No body is allowed for these statuses, so there is nothing to read or validate. */
const NO_BODY = new Set([204, 205, 304]);

function isJson(text: string): boolean {
  if (!text.trim()) return false;
  try {
    JSON.parse(text);
    return true;
  } catch {
    return false;
  }
}

/**
 * A signal that aborts when the caller's signal does, or after `ms`. A
 * timeout aborts with a TimeoutError, so it is never mistaken for the
 * caller's own cancellation.
 */
export function withDeadline(signal: AbortSignal, ms: number): { signal: AbortSignal; clear: () => void } {
  const controller = new AbortController();
  const forward = () => controller.abort(signal.reason);
  if (signal.aborted) forward();
  else signal.addEventListener("abort", forward, { once: true });
  const timer = setTimeout(
    () => controller.abort(new DOMException("The request timed out.", "TimeoutError")),
    ms,
  );
  const clear = () => {
    clearTimeout(timer);
    signal.removeEventListener("abort", forward);
  };
  return { signal: controller.signal, clear };
}

/** Settles like `pending`, or rejects with the signal's reason once it aborts. */
function untilAborted<T>(pending: Promise<T>, signal: AbortSignal): Promise<T> {
  if (signal.aborted) {
    // The work has started and nobody will wait for it: its own failure must not be left unhandled.
    pending.catch(() => undefined);
    return Promise.reject(signal.reason as unknown);
  }
  return new Promise<T>((resolve, reject) => {
    const abort = () => reject(signal.reason as unknown);
    signal.addEventListener("abort", abort, { once: true });
    pending.then(resolve, reject).finally(() => signal.removeEventListener("abort", abort));
  });
}

/**
 * The session a Clerk session token names: its `sid` claim, read from the JWT's payload without verifying the
 * token (the API verifies every token it gets; this only compares two tokens Clerk handed this page). Null when
 * there is no such claim to read: not a three-part JWT, a payload that is not base64url-encoded UTF-8 JSON, or a
 * `sid` that is not a non-empty string.
 */
export function sessionOf(token: string): string | null {
  const parts = token.split(".");
  if (parts.length !== 3) return null;
  try {
    const binary = atob((parts[1] ?? "").replaceAll("-", "+").replaceAll("_", "/"));
    const json = new TextDecoder("utf-8", { fatal: true }).decode(
      Uint8Array.from(binary, (char) => char.charCodeAt(0)),
    );
    const claims: unknown = JSON.parse(json);
    const sid = typeof claims === "object" && claims !== null ? (claims as { sid?: unknown }).sid : undefined;
    return typeof sid === "string" && sid !== "" ? sid : null;
  } catch {
    return null;
  }
}

/** Whether `fresh` belongs to the session `sent` did: both name one, and the same one. */
function sameSession(sent: string, fresh: string): boolean {
  const session = sessionOf(sent);
  return session !== null && session === sessionOf(fresh);
}

/**
 * What a transport makes of the response, under the request's deadline: `wholeBody`, unless a caller reads it another
 * way, as one must for a body that arrives over time.
 */
type Read = (response: Response) => Promise<Response>;

/** A body is read whole here, so that the deadline covers it, and a success without JSON is an error. */
async function wholeBody(response: Response): Promise<Response> {
  if (NO_BODY.has(response.status)) return response;
  const text = await response.text();
  if (response.ok && !isJson(text)) throw ApiError.unexpectedResponse(response.status);
  const { status, statusText, headers } = response;
  return new Response(text, { status, statusText, headers });
}

/**
 * Gets a session token, then sends one request and reads its body, all under
 * one deadline: a session token that never arrives (Clerk unreachable) times
 * out like a stalled API. A 401 for a request that carried a token is retried
 * once with a fresh token from Clerk (AUTH-06's silent refresh): the cached
 * token may have expired in the browser just now, and the API answers 401
 * before any handler runs, so sending the request again repeats no effect.
 * The retry goes out only with a token of the session the request was sent
 * with (the same `sid`): Clerk's fresh token is the one of the session active
 * now, which after an account switch is another user's, and a request is never
 * sent again as someone else. If Clerk has no newer token of that session, the
 * 401 stands and the screen offers sign-in. This holds for every request, reads
 * and writes alike. Network failures, a failed token lookup, and timeouts
 * become safe errors, a success response whose body is not JSON is an error
 * rather than data, and a caller's abort is re-thrown untouched.
 */
function transport(timeoutMs: number, getToken: TokenGetter, read: Read = wholeBody) {
  return async (request: Request): Promise<Response> => {
    const deadline = withDeadline(request.signal, timeoutMs);
    try {
      // A body can be read once, so the copy for the retry is taken before the first send.
      const retry = request.clone();
      const token = await untilAborted(
        getToken().catch(() => Promise.reject(ApiError.network())),
        deadline.signal,
      );
      if (token) request.headers.set("Authorization", `Bearer ${token}`);
      let response = await globalThis.fetch(request, { signal: deadline.signal });
      if (response.status === 401 && token) {
        const fresh = await untilAborted(
          getToken({ skipCache: true }).catch(() => null),
          deadline.signal,
        );
        if (fresh && fresh !== token && sameSession(token, fresh)) {
          void response.body?.cancel();
          retry.headers.set("Authorization", `Bearer ${fresh}`);
          response = await globalThis.fetch(retry, { signal: deadline.signal });
        }
      }
      return await read(response);
    } catch (error) {
      if (error instanceof ApiError) throw error;
      // The caller's own abort, whatever its reason (an AbortError unless it gave one), is theirs to see as it is.
      if (request.signal.aborted) throw request.signal.reason as unknown;
      if (deadline.signal.aborted) throw ApiError.timeout();
      if (error instanceof DOMException && error.name === "AbortError") throw error;
      throw ApiError.network();
    } finally {
      deadline.clear();
    }
  };
}

/** Unwraps a typed result, mapping failures to the error contract (API-02, FE-10). */
async function send<D>(pending: Promise<Settled<D>>): Promise<D> {
  const { data, error, response } = await pending;
  if (response.status === 204) return undefined as D;
  if (response.ok) {
    // The transport admits only JSON success bodies; anything else is not data.
    if (data === undefined) throw ApiError.unexpectedResponse(response.status);
    return data;
  }
  throw ApiError.fromResponse(response, error);
}

/**
 * Typed client for the Python API. Paths, parameters, bodies, and responses
 * are checked at compile time against the generated contract. Authenticates
 * with a short-lived Clerk session token in the Authorization header; cookies
 * are not used for API authentication (API-04).
 */
export function createApiClient(getToken: TokenGetter, options: ApiClientOptions = {}) {
  const { timeoutMs = REQUEST_TIMEOUT_MS, providerTimeoutMs = PROVIDER_TIMEOUT_MS } = options;
  const viaProvider = { fetch: transport(providerTimeoutMs, getToken) };
  const client: ApiFetchClient = createClient<paths>({
    // Same-origin: requests go to /api/v1/... on the page's own origin.
    baseUrl: "",
    fetch: transport(timeoutMs, getToken),
    headers: { Accept: "application/json" },
    // The page's own cookies only: Vercel Deployment Protection answers 401 to a request without its cookie
    // (a protected preview). The API reads none of them (API-04).
    credentials: "same-origin",
    cache: "no-store",
  });

  const org = (orgId: string) => ({ path: { org_id: orgId } });

  return {
    me: (readOptions?: ReadOptions) => send(client.GET("/api/v1/me", readInit(readOptions))),
    // pack:stripe:start
    entitlement: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/entitlement", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/entitlement", readInit(readOptions)),
      ),
    // pack:stripe:end
    listProjects: (orgId: string | null, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/projects", {
              params: { ...org(orgId), query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/projects", { params: { query }, ...readInit(readOptions) }),
      );
    },
    /**
     * Creates a project, sending `idempotencyKey` as its `Idempotency-Key` (API-05): the key of the submission
     * (`submissionKeys`), the same when the same submission is sent again, so a create that did reach the API
     * before a timeout or a lost connection is not made twice.
     */
    createProject: (orgId: string | null, name: string, idempotencyKey: string) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/projects", {
              params: { ...org(orgId), header },
              body: { name },
            })
          : client.POST("/api/v1/projects", { params: { header }, body: { name } }),
      );
    },
    deleteProject: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/projects/{project_id}", {
              params: { path: { org_id: orgId, project_id: id } },
            })
          : client.DELETE("/api/v1/projects/{project_id}", { params: { path: { project_id: id } } }),
      ),
    // pack:stripe:start
    billingStatus: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/billing/status", readInit(readOptions))),
    startCheckout: (plan: Schemas["CheckoutRequest"]["plan"], idempotencyKey: string) =>
      send(
        client.POST("/api/v1/billing/checkout", {
          params: { header: { "Idempotency-Key": idempotencyKey } },
          body: { plan },
          ...viaProvider,
        }),
      ),
    openPortal: () => send(client.POST("/api/v1/billing/portal", viaProvider)),
    /** Asks the server to re-read the signed-in user's own subscriptions from Stripe (BILL-06). */
    syncBilling: () => send(client.POST("/api/v1/billing/sync", viaProvider)),
    proInsight: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/pro/insight", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/pro/insight", readInit(readOptions)),
      ),
    // pack:stripe:end
    llmCheck: () => send(client.POST("/api/v1/llm/check", viaProvider)), // pack:llm
    llmUsage: (readOptions?: ReadOptions) => send(client.GET("/api/v1/llm/usage", readInit(readOptions))), // pack:llm
    // pack:backoffice:start
    /** The operators' console: the outbox, the jobs and the migrations (404 for everyone but operators). */
    backofficeOutbox: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/backoffice/outbox", readInit(readOptions))),
    backofficeDeadEvents: (cursor?: string | null, readOptions?: ReadOptions) =>
      send(
        client.GET("/api/v1/backoffice/outbox/dead-events", {
          params: { query: { limit: 20, cursor: cursor || undefined } },
          ...readInit(readOptions),
        }),
      ),
    backofficeJobs: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/backoffice/job-runs", readInit(readOptions))),
    backofficeMigrations: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/backoffice/migrations", readInit(readOptions))),
    // pack:backoffice:end
    // pack:websearch:start
    /** One search of the web. The query goes to the search provider. */
    webSearch: (orgId: string | null, body: Schemas["WebSearchRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/websearch", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/websearch", { body, ...viaProvider }),
      ),
    // pack:websearch:end
    /** Whether the signed-in user may use the operator tools. An answer for every user, never a 404. */
    diagnosticsAccess: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/diagnostics/access", readInit(readOptions))),
    integrations: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/diagnostics/integrations", readInit(readOptions))),
    /**
     * Runs one integration's live check. Its result is only for the screen that asked: a screen that is gone
     * aborts it (`{ signal }`). From then on the browser stops waiting and sends nothing more for it, not even
     * the retry after a 401; a retry already sent before the abort is not recalled. What the server has started
     * runs to its end.
     */
    runIntegrationCheck: (key: Schemas["IntegrationKey"], readOptions?: ReadOptions) =>
      send(
        client.POST("/api/v1/diagnostics/integrations/{key}/check", {
          params: { path: { key } },
          ...viaProvider,
          ...readInit(readOptions),
        }),
      ),
    // pack:assistant:start
    listConversations: (orgId: string | null, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/assistant/conversations", {
              params: { ...org(orgId), query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/assistant/conversations", { params: { query }, ...readInit(readOptions) }),
      );
    },
    getConversation: (orgId: string | null, id: string, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/assistant/conversations/{conversation_id}", {
              params: { path: { org_id: orgId, conversation_id: id } },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/assistant/conversations/{conversation_id}", {
              params: { path: { conversation_id: id } },
              ...readInit(readOptions),
            }),
      ),
    /** Starts a conversation, once per `idempotencyKey`, as `createProject` does. */
    createConversation: (orgId: string | null, idempotencyKey: string) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/assistant/conversations", {
              params: { ...org(orgId), header },
            })
          : client.POST("/api/v1/assistant/conversations", { params: { header } }),
      );
    },
    deleteConversation: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/assistant/conversations/{conversation_id}", {
              params: { path: { org_id: orgId, conversation_id: id } },
            })
          : client.DELETE("/api/v1/assistant/conversations/{conversation_id}", {
              params: { path: { conversation_id: id } },
            }),
      ),
    /** The newest messages of a conversation first; `cursor` gets the ones before them. */
    listMessages: (orgId: string | null, id: string, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/assistant/conversations/{conversation_id}/messages", {
              params: { path: { org_id: orgId, conversation_id: id }, query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/assistant/conversations/{conversation_id}/messages", {
              params: { path: { conversation_id: id }, query },
              ...readInit(readOptions),
            }),
      );
    },
    /**
     * Sends a message and hands the events of the answer to `onEvent` as they arrive. It resolves to the event that
     * ended the answer, or to null when the stream ended without one (an interrupted answer). What refuses the run
     * rejects with an ApiError before any event; the answer has `providerTimeoutMs` to begin, and `signal` stops
     * it at any time (the read then rejects with the abort). Sending `message.id` again starts nothing (AST-07).
     */
    sendMessage: async (
      orgId: string | null,
      id: string,
      message: Schemas["MessageSend"],
      options: { signal?: AbortSignal; onEvent: (event: AssistantEvent) => void },
    ): Promise<AnswerEnd | null> => {
      const request = {
        body: message,
        parseAs: "stream" as const,
        headers: { Accept: "text/event-stream" },
        fetch: transport(providerTimeoutMs, getToken, eventStream),
        ...(options.signal && { signal: options.signal }),
      };
      const body = await send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/assistant/conversations/{conversation_id}/messages", {
              params: { path: { org_id: orgId, conversation_id: id } },
              ...request,
            })
          : client.POST("/api/v1/assistant/conversations/{conversation_id}/messages", {
              params: { path: { conversation_id: id } },
              ...request,
            }),
      );
      if (!body) throw ApiError.unexpectedResponse(200);
      return readAnswer(body, options);
    },
    // pack:assistant:end
    // pack:scrape:start
    /** The page at `url` as Markdown. The server waits for the page's site, so this may take long. */
    scrapePage: (orgId: string | null, url: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/scrape", { params: org(orgId), body: { url }, ...viaProvider })
          : client.POST("/api/v1/scrape", { body: { url }, ...viaProvider }),
      ),
    listSitePages: (orgId: string | null, url: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/scrape/pages", {
              params: org(orgId),
              body: { url },
              ...viaProvider,
            })
          : client.POST("/api/v1/scrape/pages", { body: { url }, ...viaProvider }),
      ),
    // pack:scrape:end
    // pack:scholar:start
    /** One search of the scholarly index. The query goes to the index, and never stands in an address. */
    scholarSearch: (orgId: string | null, body: Schemas["ScholarSearchRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/scholar/search", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/scholar/search", { body, ...viaProvider }),
      ),
    /** The work that has `doi`, written in any way people paste one. NOT_FOUND where the index has no such work. */
    scholarLookup: (orgId: string | null, doi: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/scholar/lookup", {
              params: org(orgId),
              body: { doi },
              ...viaProvider,
            })
          : client.POST("/api/v1/scholar/lookup", { body: { doi }, ...viaProvider }),
      ),
    /** `works` cited in a style. The server writes the citations itself and asks no index: the usual deadline holds. */
    scholarCitations: (orgId: string | null, body: Schemas["ScholarCitationsRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/scholar/citations", { params: org(orgId), body })
          : client.POST("/api/v1/scholar/citations", { body }),
      ),
    // pack:scholar:end
    // pack:files:start
    listFiles: (orgId: string | null, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/files", {
              params: { ...org(orgId), query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/files", { params: { query }, ...readInit(readOptions) }),
      );
    },
    /**
     * Declares a file and answers where to send its bytes: the browser makes that request itself, straight to the
     * store, without this client and without a session token. `idempotencyKey` is the submission's, as for any
     * create (API-05). Then `completeFile`.
     */
    createFile: (orgId: string | null, body: Schemas["NewFile"], idempotencyKey: string) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/files", { params: { ...org(orgId), header }, body })
          : client.POST("/api/v1/files", { params: { header }, body }),
      );
    },
    getFile: (orgId: string | null, id: string, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/files/{file_id}", {
              params: { path: { org_id: orgId, file_id: id } },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/files/{file_id}", {
              params: { path: { file_id: id } },
              ...readInit(readOptions),
            }),
      ),
    /** Confirms that the bytes are in the store, which the API then asks: the longer deadline. */
    completeFile: (orgId: string | null, id: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/files/{file_id}/complete", {
              params: { path: { org_id: orgId, file_id: id } },
              ...viaProvider,
            })
          : client.POST("/api/v1/files/{file_id}/complete", {
              params: { path: { file_id: id } },
              ...viaProvider,
            }),
      ),
    /** An address that downloads the file and expires. */
    downloadFile: (orgId: string | null, id: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/files/{file_id}/download", {
              params: { path: { org_id: orgId, file_id: id } },
            })
          : client.POST("/api/v1/files/{file_id}/download", { params: { path: { file_id: id } } }),
      ),
    fileText: (orgId: string | null, id: string, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/files/{file_id}/text", {
              params: { path: { org_id: orgId, file_id: id }, query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/files/{file_id}/text", {
              params: { path: { file_id: id }, query },
              ...readInit(readOptions),
            }),
      );
    },
    deleteFile: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/files/{file_id}", {
              params: { path: { org_id: orgId, file_id: id } },
            })
          : client.DELETE("/api/v1/files/{file_id}", { params: { path: { file_id: id } } }),
      ),
    // pack:files:end
    // pack:rag:start
    /** The documents of a knowledge base, newest first. The page also says what the caller may do there (`can`). */
    listKnowledgeDocuments: (orgId: string | null, cursor?: string | null, readOptions?: ReadOptions) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/rag/documents", {
              params: { ...org(orgId), query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/rag/documents", { params: { query }, ...readInit(readOptions) }),
      );
    },
    getKnowledgeDocument: (orgId: string | null, id: string, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/rag/documents/{document_id}", {
              params: { path: { org_id: orgId, document_id: id } },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/rag/documents/{document_id}", {
              params: { path: { document_id: id } },
              ...readInit(readOptions),
            }),
      ),
    /** Adds a file or a text; `idempotencyKey` is the submission's, as for any create (API-05). */
    createKnowledgeDocument: (
      orgId: string | null,
      body: Schemas["NewDocumentRequest"],
      idempotencyKey: string,
    ) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rag/documents", { params: { ...org(orgId), header }, body })
          : client.POST("/api/v1/rag/documents", { params: { header }, body }),
      );
    },
    deleteKnowledgeDocument: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/rag/documents/{document_id}", {
              params: { path: { org_id: orgId, document_id: id } },
            })
          : client.DELETE("/api/v1/rag/documents/{document_id}", { params: { path: { document_id: id } } }),
      ),
    retryKnowledgeDocument: (orgId: string | null, id: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rag/documents/{document_id}/retry", {
              params: { path: { org_id: orgId, document_id: id } },
            })
          : client.POST("/api/v1/rag/documents/{document_id}/retry", {
              params: { path: { document_id: id } },
            }),
      ),
    // pack:scrape:start
    /** Reads a web page, which takes as long as its server does, and adds its text: the longer deadline. */
    addKnowledgePage: (orgId: string | null, body: Schemas["NewPageRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rag/pages", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/rag/pages", { body, ...viaProvider }),
      ),
    // pack:scrape:end
    /** Passages near a query: the embedding model is asked, so the longer deadline. The query is in the body. */
    searchKnowledge: (orgId: string | null, body: Schemas["SearchRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rag/search", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/rag/search", { body, ...viaProvider }),
      ),
    /** An answer that cites its passages: a model writes it, so the longer deadline. */
    askKnowledge: (orgId: string | null, body: Schemas["AnswerRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rag/answer", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/rag/answer", { body, ...viaProvider }),
      ),
    // pack:rag:end
    // pack:notifications:start
    /** The signed-in user's notifications, newest first, with how many are unread. */
    listNotifications: (cursor?: string | null, readOptions?: ReadOptions) =>
      send(
        client.GET("/api/v1/notifications", {
          params: { query: { limit: 20, cursor: cursor || undefined } },
          ...readInit(readOptions),
        }),
      ),
    /** How many are unread, for the bell: the list with its newest item only. */
    unreadNotifications: (readOptions?: ReadOptions) =>
      send(
        client.GET("/api/v1/notifications", { params: { query: { limit: 1 } }, ...readInit(readOptions) }),
      ),
    markNotificationRead: (id: string) =>
      send(
        client.POST("/api/v1/notifications/{notification_id}/read", {
          params: { path: { notification_id: id } },
        }),
      ),
    /** Marks `upTo`, the newest notification on screen, and every older one as read. */
    markAllNotificationsRead: (upTo: string) =>
      send(client.POST("/api/v1/notifications/read-all", { body: { up_to: upTo } })),
    notificationPreferences: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/notifications/preferences", readInit(readOptions))),
    setNotificationPreference: (kind: string, enabled: boolean) =>
      send(
        client.PUT("/api/v1/notifications/preferences/{kind}", {
          params: { path: { kind } },
          body: { enabled },
        }),
      ),
    // pack:notifications:end
    // pack:audit:start
    /** The audit log of an organization, or of your personal workspace, newest first. */
    listAuditLog: (
      orgId: string | null,
      query: paths["/api/v1/audit-log"]["get"]["parameters"]["query"] = {},
      readOptions?: ReadOptions,
    ) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/audit-log", {
              params: { ...org(orgId), query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/audit-log", { params: { query }, ...readInit(readOptions) }),
      ),
    /** Entries of at most 31 days as CSV or JSON Lines, at most 10,000 a time. The server records each export. */
    exportAuditLog: (orgId: string | null, body: Schemas["AuditLogExportRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/audit-log/export", { params: org(orgId), body })
          : client.POST("/api/v1/audit-log/export", { body }),
      ),
    // pack:audit:end
    // pack:outgoing-webhooks:start
    listWebhookEndpoints: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/webhook-endpoints", {
              params: org(orgId),
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/webhook-endpoints", readInit(readOptions)),
      ),
    createWebhookEndpoint: (
      orgId: string | null,
      body: Schemas["WebhookEndpointCreate"],
      idempotencyKey: string,
    ) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/webhook-endpoints", {
              params: { ...org(orgId), header },
              body,
            })
          : client.POST("/api/v1/webhook-endpoints", { params: { header }, body }),
      );
    },
    setWebhookEndpoint: (orgId: string | null, id: string, body: Schemas["WebhookEndpointChange"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}", {
              params: { path: { org_id: orgId, endpoint_id: id } },
              body,
            })
          : client.POST("/api/v1/webhook-endpoints/{endpoint_id}", {
              params: { path: { endpoint_id: id } },
              body,
            }),
      ),
    deleteWebhookEndpoint: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}", {
              params: { path: { org_id: orgId, endpoint_id: id } },
            })
          : client.DELETE("/api/v1/webhook-endpoints/{endpoint_id}", {
              params: { path: { endpoint_id: id } },
            }),
      ),
    openWebhookSecret: (orgId: string | null, id: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}/secret", {
              params: { path: { org_id: orgId, endpoint_id: id } },
            })
          : client.POST("/api/v1/webhook-endpoints/{endpoint_id}/secret", {
              params: { path: { endpoint_id: id } },
            }),
      ),
    startWebhookSecretRotation: (orgId: string | null, id: string, version: number) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}/rotate-secret", {
              params: { path: { org_id: orgId, endpoint_id: id } },
              body: { version },
            })
          : client.POST("/api/v1/webhook-endpoints/{endpoint_id}/rotate-secret", {
              params: { path: { endpoint_id: id } },
              body: { version },
            }),
      ),
    startWebhookTest: (orgId: string | null, id: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}/test", {
              params: { path: { org_id: orgId, endpoint_id: id } },
            })
          : client.POST("/api/v1/webhook-endpoints/{endpoint_id}/test", {
              params: { path: { endpoint_id: id } },
            }),
      ),
    listWebhookDeliveries: (
      orgId: string | null,
      id: string,
      cursor?: string | null,
      readOptions?: ReadOptions,
    ) => {
      const query = { limit: 20, cursor: cursor || undefined };
      return send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}/deliveries", {
              params: { path: { org_id: orgId, endpoint_id: id }, query },
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/webhook-endpoints/{endpoint_id}/deliveries", {
              params: { path: { endpoint_id: id }, query },
              ...readInit(readOptions),
            }),
      );
    },
    startWebhookRedelivery: (orgId: string | null, id: string, deliveryId: string) =>
      send(
        orgId
          ? client.POST(
              "/api/v1/orgs/{org_id}/webhook-endpoints/{endpoint_id}/deliveries/{delivery_id}/redeliver",
              {
                params: { path: { org_id: orgId, endpoint_id: id, delivery_id: deliveryId } },
              },
            )
          : client.POST("/api/v1/webhook-endpoints/{endpoint_id}/deliveries/{delivery_id}/redeliver", {
              params: { path: { endpoint_id: id, delivery_id: deliveryId } },
            }),
      ),
    // pack:outgoing-webhooks:end
    // pack:rerank:start
    /** One reranking call. The question and the passages go to the reranking provider. */
    rerank: (orgId: string | null, body: Schemas["RerankRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/rerank", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/rerank", { body, ...viaProvider }),
      ),
    // pack:rerank:end
    // pack:app-search:start
    /**
     * One search over the app's own rows: the caller's own, or one organization's. A POST, so that the words are
     * in no address (FIND-03), and a read all the same: the search box aborts the one it replaces (`{ signal }`).
     */
    appSearch: (orgId: string | null, body: Schemas["AppSearchRequest"], readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/search", {
              params: org(orgId),
              body,
              ...readInit(readOptions),
            })
          : client.POST("/api/v1/search", { body, ...readInit(readOptions) }),
      ),
    // pack:app-search:end
    // pack:nlp:start
    /** The languages a text can be translated to or summarized in, each with the tag to ask for it with. */
    textLanguages: (readOptions?: ReadOptions) =>
      send(client.GET("/api/v1/nlp/languages", readInit(readOptions))),
    /** A summary of a text. A model writes it, part by part for a long text: the longer deadline. */
    summarizeText: (orgId: string | null, body: Schemas["SummarizeRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/nlp/summarize", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/nlp/summarize", { body, ...viaProvider }),
      ),
    /** The labels a text fits, of those offered. A model chooses them: the longer deadline. */
    classifyText: (orgId: string | null, body: Schemas["ClassifyRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/nlp/classify", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/nlp/classify", { body, ...viaProvider }),
      ),
    /** The value of each field in a text. A model reads them: the longer deadline. */
    extractFromText: (orgId: string | null, body: Schemas["ExtractRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/nlp/extract", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/nlp/extract", { body, ...viaProvider }),
      ),
    /** A text in another language. A model writes it, part by part for a long text: the longer deadline. */
    translateText: (orgId: string | null, body: Schemas["TranslateRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/nlp/translate", { params: org(orgId), body, ...viaProvider })
          : client.POST("/api/v1/nlp/translate", { body, ...viaProvider }),
      ),
    /** A text with a mark where an IBAN, an address or a number stood. No model is asked. */
    redactFromText: (orgId: string | null, body: Schemas["RedactRequest"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/nlp/redact", { params: org(orgId), body })
          : client.POST("/api/v1/nlp/redact", { body }),
      ),
    // pack:nlp:end
    // pack:feature-flags:start
    /** The caller's value of each public feature flag, for what a page shows: never for what is allowed. */
    featureFlags: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/feature-flags", {
              params: org(orgId),
              ...readInit(readOptions),
            })
          : client.GET("/api/v1/feature-flags", readInit(readOptions)),
      ),
    // pack:feature-flags:end
    // pack:first-steps:start
    /** The caller's first steps in this context, each with whether it is done, and whether they put the list away. */
    firstSteps: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/first-steps", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/first-steps", readInit(readOptions)),
      ),
    /** Puts the caller's list of first steps away in this context, or shows it again (STEP-04). */
    setFirstStepsDismissed: (orgId: string | null, dismissed: boolean) =>
      send(
        orgId
          ? client.PUT("/api/v1/orgs/{org_id}/first-steps/dismissal", {
              params: org(orgId),
              body: { dismissed },
            })
          : client.PUT("/api/v1/first-steps/dismissal", { body: { dismissed } }),
      ),
    // pack:first-steps:end
    // pack:import-export:start
    /** The kinds of rows the caller may export or import in this context, with their columns (CSV-01). */
    rowFormats: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/row-formats", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/row-formats", readInit(readOptions)),
      ),
    /** One CSV file of a kind's rows: from the start, or after the file before it, by its cursor (CSV-03). */
    exportRows: async (
      orgId: string | null,
      kind: string,
      cursor: string | null,
      readOptions?: ReadOptions,
    ) => {
      const query = { cursor: cursor ?? undefined };
      const request = {
        ...readInit(readOptions),
        parseAs: "blob" as const,
        headers: { Accept: "text/csv" },
        fetch: transport(timeoutMs, getToken, csvBody),
      };
      const settled = await (orgId
        ? client.GET("/api/v1/orgs/{org_id}/exports/{kind}", {
            params: { path: { org_id: orgId, kind }, query },
            ...request,
          })
        : client.GET("/api/v1/exports/{kind}", { params: { path: { kind }, query }, ...request }));
      return rowFile(await send(Promise.resolve(settled)), settled.response.headers, kind);
    },
    /** What an import of `text` would do, writing nothing (CSV-05). */
    checkImport: (orgId: string | null, kind: string, text: string) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/imports/{kind}/check", {
              params: { path: { org_id: orgId, kind } },
              body: { text },
            })
          : client.POST("/api/v1/imports/{kind}/check", { params: { path: { kind } }, body: { text } }),
      ),
    /**
     * Imports `text`, every row or none, once for `idempotencyKey` (API-05). A thousand rows take a while: the longer
     * deadline.
     */
    importRows: (orgId: string | null, kind: string, text: string, idempotencyKey: string) => {
      const header = { "Idempotency-Key": idempotencyKey };
      return send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/imports/{kind}", {
              params: { path: { org_id: orgId, kind }, header },
              body: { text },
              ...viaProvider,
            })
          : client.POST("/api/v1/imports/{kind}", {
              params: { path: { kind }, header },
              body: { text },
              ...viaProvider,
            }),
      );
    },
    // pack:import-export:end
    // pack:api-keys:start
    /** The caller's keys of the app's API in this context, what may be done with them and what a new one may hold. */
    listApiKeys: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/api-keys", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/api-keys", readInit(readOptions)),
      ),
    /**
     * Makes a key: this answer holds its text, and no other does. No `Idempotency-Key`: the stored answer would keep
     * the key's text. A request whose answer is lost may have made a key, which the list then shows.
     */
    createApiKey: (orgId: string | null, body: Schemas["ApiKeyCreate"]) =>
      send(
        orgId
          ? client.POST("/api/v1/orgs/{org_id}/api-keys", { params: org(orgId), body })
          : client.POST("/api/v1/api-keys", { body }),
      ),
    revokeApiKey: (orgId: string | null, id: string): Promise<void> =>
      send(
        orgId
          ? client.DELETE("/api/v1/orgs/{org_id}/api-keys/{key_id}", {
              params: { path: { org_id: orgId, key_id: id } },
            })
          : client.DELETE("/api/v1/api-keys/{key_id}", { params: { path: { key_id: id } } }),
      ),
    // pack:api-keys:end
    // pack:ocr:start
    /** Whether scans are read, and how many pages of today are left to the caller. */
    getOcr: (orgId: string | null, readOptions?: ReadOptions) =>
      send(
        orgId
          ? client.GET("/api/v1/orgs/{org_id}/ocr", { params: org(orgId), ...readInit(readOptions) })
          : client.GET("/api/v1/ocr", readInit(readOptions)),
      ),
    // pack:ocr:end
    // new:module:client (pnpm new:module adds methods above this line)
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** The keys of one create form's submissions: see `submissionKeys`. */
export type SubmissionKeys = {
  /** The key of `submission`: the key of the last one when it is the same, a new key when it differs. */
  keyFor: (submission: string) => string;
  /** The last submission was created: the next one is a new create, with a new key, even when it is the same. */
  succeeded: () => void;
};

/**
 * One `Idempotency-Key` per submission of a create form (API-05). Pressing the button again for the same
 * submission after a failure (a timeout, a lost connection, a 409 while the first attempt still runs) sends the
 * same key: if the first attempt did create, the API answers with its response instead of creating again, and if
 * it failed, it stored nothing and runs again. Another submission, or the same one after a success, gets a new key.
 * `submission` is what the form sends, as text (the trimmed name). The keys last as long as the form: a form that
 * mounts anew starts with none. Nothing is retried by itself (see `useAction`).
 */
export function submissionKeys(newKey: () => string = () => crypto.randomUUID()): SubmissionKeys {
  let last: { submission: string; key: string } | null = null;
  return {
    keyFor: (submission) => {
      if (last?.submission !== submission) last = { submission, key: newKey() };
      return last.key;
    },
    succeeded: () => {
      last = null;
    },
  };
}

// pack:stripe:start
/**
 * Only same-origin, Stripe-hosted, or the account's Stripe custom domain are followed (SEC-14).
 * The API has already checked the host; this is the browser's own check of what it navigates to.
 */
export function isAllowedRedirect(
  url: string,
  currentOrigin: string,
  customDomain: string = publicEnv.stripeCustomDomain,
): boolean {
  try {
    const target = new URL(url, currentOrigin);
    if (target.origin === currentOrigin) return true;
    if (target.protocol !== "https:") return false;
    return (
      /(^|\.)stripe\.com$/.test(target.hostname) || (customDomain !== "" && target.hostname === customDomain)
    );
  } catch {
    return false;
  }
}
// pack:stripe:end
