/**
 * Where the workbench finds the L00 read-only API (W8). The default is explicit: the same
 * origin under /api/v1, which `vite` and `vite preview` proxy to lp-api on 127.0.0.1:8700
 * (LP_API_URL overrides the proxy target). Set VITE_LP_API_BASE at build time to point a
 * built workbench somewhere else.
 */
export const DEFAULT_API_BASE = "/api/v1";

const configured = import.meta.env.VITE_LP_API_BASE;

export const API_BASE: string = configured === undefined || configured.trim() === "" ? DEFAULT_API_BASE : configured.trim();

/** W2: the one command that creates the dataset every run-backed screen reads. */
export const CREATE_DATASET_COMMAND = "uv run lp-chaos generate --seed 42 --rows 100000 --force";

/** How to start the API the workbench talks to. */
export const START_API_COMMAND = "uv run --frozen lp-api serve";
