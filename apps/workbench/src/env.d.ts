/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base URL of the L00 read-only API. Default "/api/v1" (proxied by Vite to 127.0.0.1:8700). */
  readonly VITE_LP_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
