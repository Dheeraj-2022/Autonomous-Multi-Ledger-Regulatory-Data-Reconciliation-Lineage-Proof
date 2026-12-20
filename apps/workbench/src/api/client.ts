/**
 * The workbench's only door to data: a typed client for the L00 read-only API.
 *
 * Every method is typed by the generated contract (schema.d.ts). Responses are checked for the
 * `{meta, data}` envelope; anything else (an error envelope, a proxy page, a dropped connection,
 * a body that is not JSON) becomes an ApiError. There is no fallback data, no cache and no retry
 * here: the caller shows the error and lets the operator retry.
 */
import { API_BASE } from "../config";
import type { paths } from "./schema";
import type { BreakQuery, DocumentQuery, Meta, SamplesQuery } from "./types";

export type ApiErrorKind = "http" | "network" | "decode";

export class ApiError extends Error {
  override readonly name = "ApiError";

  constructor(
    readonly kind: ApiErrorKind,
    /** HTTP status, or null when no response arrived. */
    readonly status: number | null,
    /** The API's stable error code (e.g. artifact_unavailable), or a client-side code. */
    readonly code: string,
    message: string,
    /** The API's detail text (for artifact_unavailable: the command that creates the artifact). */
    readonly detail: string | null,
  ) {
    super(message);
  }
}

export interface Envelope<T> {
  meta: Meta;
  data: T;
}

type QueryValue = string | number | boolean | null | undefined;
export type Query = Readonly<Record<string, QueryValue>>;

/** `${base}/${segments}` with each segment percent-encoded and empty query values dropped. */
export function buildUrl(base: string, segments: readonly string[], query: Query): string {
  const root = base.replace(/\/+$/, "");
  const path = segments.map((s) => encodeURIComponent(s)).join("/");
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === null || value === undefined || value === "") continue;
    params.append(key, String(value));
  }
  const qs = params.toString();
  return `${root}/${path}${qs === "" ? "" : `?${qs}`}`;
}

type GetPath = { [P in keyof paths]: paths[P] extends { get: unknown } ? P : never }[keyof paths];
type Ok<P extends GetPath> = paths[P]["get"]["responses"][200]["content"]["application/json"];

const PREFIX = "/api/v1/";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isEnvelope(value: unknown): value is Envelope<unknown> {
  if (!isRecord(value) || !("data" in value) || !isRecord(value["meta"])) return false;
  const meta = value["meta"];
  return meta["api_version"] === "v1" && typeof meta["data_class"] === "string" && Array.isArray(meta["sources"]);
}

function errorEnvelope(value: unknown): { code: string; message: string; detail: string | null } | null {
  if (!isRecord(value) || !isRecord(value["error"])) return null;
  const { code, message, detail } = value["error"];
  if (typeof code !== "string" || typeof message !== "string") return null;
  return { code, message, detail: typeof detail === "string" ? detail : null };
}

function describe(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

export class ApiClient {
  readonly baseUrl: string;
  private readonly fetchFn: typeof fetch;

  constructor(baseUrl: string, fetchFn?: typeof fetch) {
    this.baseUrl = baseUrl;
    // Bind lazily so tests can swap globalThis.fetch and the browser's fetch keeps its receiver.
    this.fetchFn = fetchFn ?? ((input, init) => globalThis.fetch(input, init));
  }

  private async get<P extends GetPath>(
    template: P,
    params: Readonly<Record<string, string>>,
    query: Query,
    signal: AbortSignal | undefined,
  ): Promise<Ok<P>> {
    const segments = template
      .slice(PREFIX.length)
      .split("/")
      .map((part) => {
        const name = /^\{(\w+)\}$/.exec(part)?.[1];
        if (name === undefined) return part;
        const value = params[name];
        if (value === undefined) throw new Error(`missing path parameter ${name} for ${template}`);
        return value;
      });
    const url = buildUrl(this.baseUrl, segments, query);
    const init: RequestInit = { method: "GET", headers: { Accept: "application/json" } };
    if (signal !== undefined) init.signal = signal;

    let response: Response;
    try {
      response = await this.fetchFn(url, init);
    } catch (reason) {
      if (signal?.aborted === true) throw reason;
      throw new ApiError("network", null, "network_error", `The API could not be reached: ${describe(reason)}`, null);
    }

    const text = await response.text();
    let body: unknown;
    let parsed = true;
    try {
      body = JSON.parse(text);
    } catch {
      parsed = false;
    }

    if (!response.ok) {
      const envelope = parsed ? errorEnvelope(body) : null;
      if (envelope !== null) throw new ApiError("http", response.status, envelope.code, envelope.message, envelope.detail);
      throw new ApiError(
        "http",
        response.status,
        "no_error_envelope",
        `HTTP ${String(response.status)} without the API's error envelope. Is lp-api running behind the proxy?`,
        null,
      );
    }
    if (!parsed) throw new ApiError("decode", response.status, "invalid_json", "The API response is not JSON.", null);
    if (!isEnvelope(body)) {
      throw new ApiError("decode", response.status, "bad_envelope", "The API response lacks the {meta, data} envelope.", null);
    }
    // The envelope is checked; the payload's shape is the generated contract's.
    return body as Ok<P>;
  }

  health(signal?: AbortSignal) {
    return this.get("/api/v1/health", {}, {}, signal);
  }
  capabilities(signal?: AbortSignal) {
    return this.get("/api/v1/capabilities", {}, {}, signal);
  }
  status(signal?: AbortSignal) {
    return this.get("/api/v1/status", {}, {}, signal);
  }
  gateLog(signal?: AbortSignal) {
    return this.get("/api/v1/gate/local-log", {}, {}, signal);
  }
  configs(signal?: AbortSignal) {
    return this.get("/api/v1/configs", {}, {}, signal);
  }
  golden(signal?: AbortSignal) {
    return this.get("/api/v1/golden", {}, {}, signal);
  }
  goldenRecord(goldenId: string, signal?: AbortSignal) {
    return this.get("/api/v1/golden/{golden_id}", { golden_id: goldenId }, {}, signal);
  }
  runs(signal?: AbortSignal) {
    return this.get("/api/v1/runs", {}, {}, signal);
  }
  run(runId: string, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}", { run_id: runId }, {}, signal);
  }
  samples(runId: string, query: SamplesQuery = {}, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/samples", { run_id: runId }, query, signal);
  }
  integrity(runId: string, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/integrity", { run_id: runId }, {}, signal);
  }
  breaks(runId: string, query: BreakQuery = {}, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/breaks", { run_id: runId }, query, signal);
  }
  breakDetail(runId: string, breakId: string, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/breaks/{break_id}", { run_id: runId, break_id: breakId }, {}, signal);
  }
  documents(runId: string, query: DocumentQuery = {}, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/documents", { run_id: runId }, query, signal);
  }
  document(runId: string, docId: string, signal?: AbortSignal) {
    return this.get("/api/v1/runs/{run_id}/documents/{doc_id}", { run_id: runId, doc_id: docId }, {}, signal);
  }
}

/** The client the app uses, on the configured base (config.ts). Views take it as a prop default. */
export const api = new ApiClient(API_BASE);
