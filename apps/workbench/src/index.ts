/**
 * Operator workbench. L00 ships only the strict toolchain; the UI is out of scope.
 */
export const WORKBENCH_LAYER = "L00" as const;

export type WorkbenchLayer = typeof WORKBENCH_LAYER;
