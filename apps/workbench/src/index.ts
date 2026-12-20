/**
 * Operator workbench for Layer 00 (foundation and golden sandbox). It reads static
 * fixture snapshots only; see README.md for what is real and what is not built yet.
 */
export const WORKBENCH_LAYER = "L00" as const;

export type WorkbenchLayer = typeof WORKBENCH_LAYER;
