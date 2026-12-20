/**
 * Operator workbench for Layer 00 (foundation and golden sandbox). It reads the local,
 * read-only L00 API (services/api) and nothing else; see README.md for what is real and what
 * is not built yet.
 */
export const WORKBENCH_LAYER = "L00" as const;

export type WorkbenchLayer = typeof WORKBENCH_LAYER;
