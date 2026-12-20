/**
 * Names for the generated API types (W4). Every model here is an alias of schema.d.ts, which
 * openapi-typescript renders from the FastAPI contract. Never hand-write a model in this file.
 */
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type Meta = Schemas["Meta"];
export type SourceRef = Schemas["SourceRef"];
export type ErrorDetail = Schemas["ErrorDetail"];
export type Money = Schemas["Money"];
export type PageInfo = Schemas["PageInfo"];

export type Health = Schemas["Health"];
export type Capabilities = Schemas["Capabilities"];
export type Capability = Schemas["Capability"];

export type StatusReport = Schemas["StatusReport"];
export type GateStep = Schemas["GateStep"];
export type GateStepState = GateStep["state"];
export type KnownGap = Schemas["KnownGap"];
export type LocalGateLog = Schemas["LocalGateLog"];
export type LogStep = Schemas["LogStep"];
export type Configs = Schemas["Configs"];
export type ConfigFile = Schemas["ConfigFile"];
export type ConfigRef = Schemas["ConfigRef"];

export type GoldenSummary = Schemas["GoldenSummary"];
export type GoldenRow = Schemas["GoldenRow"];
export type GoldenRecord = Schemas["GoldenRecord"];
export type Citation = Schemas["Citation"];

export type RunList = Schemas["RunList"];
export type RunListItem = Schemas["RunListItem"];
export type RunIdentity = Schemas["RunIdentity"];
export type RunDetail = Schemas["RunDetail"];
export type EffectiveConfig = Schemas["EffectiveConfig"];
export type ManifestSummary = Schemas["ManifestSummary"];
export type VerifierQuote = Schemas["VerifierQuote"];
export type RunSamples = Schemas["RunSamples"];
export type FileSample = Schemas["FileSample"];
export type RunIntegrity = Schemas["RunIntegrity"];
export type HashComparison = Schemas["HashComparison"];
export type FileIssue = Schemas["FileIssue"];

export type BreakCategory = Schemas["BreakCategory"];
export type BreakSubtype = Schemas["BreakSubtype"];
export type KeyKind = Schemas["KeyKind"];
export type BreakPage = Schemas["BreakPage"];
export type BreakSummary = Schemas["BreakSummary"];
export type BreakDetail = Schemas["BreakDetail"];
export type Finding = Schemas["Finding"];

export type DocumentPage = Schemas["DocumentPage"];
export type DocumentSummary = Schemas["DocumentSummary"];
export type DocumentView = Schemas["DocumentView"];
export type DocumentDetail = Schemas["DocumentDetail"];
export type DocumentPreview = Schemas["DocumentPreview"];
export type DocumentFormat = DocumentDetail["format"];
export type Locator = Schemas["Locator"];

type QueryOf<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer Q } } } ? NonNullable<Q> : never;

export type BreakQuery = QueryOf<"/api/v1/runs/{run_id}/breaks">;
export type DocumentQuery = QueryOf<"/api/v1/runs/{run_id}/documents">;
export type SamplesQuery = QueryOf<"/api/v1/runs/{run_id}/samples">;
