import type {
  BreaksFixture,
  ConfigsFixture,
  DocumentsFixture,
  EvidencePreview,
  GateLogFixture,
  GoldenFixture,
  RunFixture,
  StatusFixture,
} from "./types";

/**
 * Everything the workbench reads goes through this interface. L00 has no API, so the only
 * implementation reads static JSON snapshots. A later layer can supply an HTTP-backed
 * implementation with the same shape: no view imports `fetch` or a fixture path.
 */
export interface WorkbenchDataSource {
  readonly mode: "fixture-snapshot";
  status(): Promise<StatusFixture>;
  gateLog(): Promise<GateLogFixture>;
  configs(): Promise<ConfigsFixture>;
  golden(): Promise<GoldenFixture>;
  /** The single dataset snapshotted for L00, or null when no snapshot was extracted. */
  run(): Promise<RunFixture | null>;
  breaks(): Promise<BreaksFixture | null>;
  documents(): Promise<DocumentsFixture | null>;
  evidence(docId: string): Promise<EvidencePreview | null>;
}

export class UnavailableError extends Error {
  override readonly name = "UnavailableError";
}

const DOC_ID = /^DOC-\d{8}$/;

function expectObject(value: unknown, what: string): Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    throw new TypeError(`${what}: expected a JSON object`);
  }
  return value as Record<string, unknown>;
}

/**
 * Minimal boundary check: the fixture is an object carrying the keys its type promises.
 * Callers then narrow it to their fixture type; the fixtures test pins the full shapes.
 */
export function checkShape(value: unknown, what: string, keys: readonly string[]): object {
  const obj = expectObject(value, what);
  const missing = keys.filter((k) => !(k in obj));
  if (missing.length > 0) {
    throw new TypeError(`${what}: missing ${missing.join(", ")}`);
  }
  return obj;
}

export class FixtureDataSource implements WorkbenchDataSource {
  readonly mode = "fixture-snapshot" as const;
  private readonly cache = new Map<string, Promise<unknown>>();

  constructor(
    private readonly base: string,
    private readonly fetcher: typeof fetch = (input, init) => fetch(input, init),
  ) {}

  private load(name: string, optional: boolean): Promise<unknown> {
    const hit = this.cache.get(name);
    if (hit !== undefined) return hit;
    const pending = this.fetcher(`${this.base}fixtures/${name}`).then(async (res) => {
      if (res.status === 404 && optional) return null;
      if (!res.ok) throw new UnavailableError(`fixtures/${name}: HTTP ${String(res.status)}`);
      return (await res.json()) as unknown;
    });
    pending.catch(() => this.cache.delete(name));
    this.cache.set(name, pending);
    return pending;
  }

  async status(): Promise<StatusFixture> {
    return checkShape(await this.load("status.json", false), "status.json", ["steps", "provenance"]) as StatusFixture;
  }

  async gateLog(): Promise<GateLogFixture> {
    const value = await this.load("gate-log.json", true);
    if (value === null) return { present: false, report_present: false };
    return checkShape(value, "gate-log.json", ["present", "report_present"]) as GateLogFixture;
  }

  async configs(): Promise<ConfigsFixture> {
    return checkShape(await this.load("configs.json", false), "configs.json", ["files"]) as ConfigsFixture;
  }

  async golden(): Promise<GoldenFixture> {
    return checkShape(await this.load("golden.json", false), "golden.json", ["records", "source_run"]) as GoldenFixture;
  }

  async run(): Promise<RunFixture | null> {
    const value = await this.load("run-seed-42.json", true);
    return value === null ? null : (checkShape(value, "run-seed-42.json", ["run", "summary"]) as RunFixture);
  }

  async breaks(): Promise<BreaksFixture | null> {
    const value = await this.load("breaks.json", true);
    return value === null ? null : (checkShape(value, "breaks.json", ["breaks", "list_cap"]) as BreaksFixture);
  }

  async documents(): Promise<DocumentsFixture | null> {
    const value = await this.load("documents.json", true);
    return value === null ? null : (checkShape(value, "documents.json", ["documents"]) as DocumentsFixture);
  }

  async evidence(docId: string): Promise<EvidencePreview | null> {
    if (!DOC_ID.test(docId)) throw new RangeError(`not a document id: ${docId}`);
    const value = await this.load(`evidence/${docId}.json`, true);
    return value === null ? null : (checkShape(value, `evidence/${docId}.json`, ["pages"]) as EvidencePreview);
  }
}
