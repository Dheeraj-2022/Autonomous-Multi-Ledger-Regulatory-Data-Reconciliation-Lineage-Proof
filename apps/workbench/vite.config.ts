import { defineConfig } from "vitest/config";

// W8: the browser calls same-origin /api; `vite` and `vite preview` forward it to lp-api, which
// binds 127.0.0.1:8700 by default. LP_API_URL overrides the target, LP_WORKBENCH_HOST/PORT the
// dev server (loopback by default). JSX (react-jsx, React import source) comes from tsconfig.
const apiTarget = process.env["LP_API_URL"] ?? "http://127.0.0.1:8700";
const host = process.env["LP_WORKBENCH_HOST"] ?? "127.0.0.1";
const port = Number.parseInt(process.env["LP_WORKBENCH_PORT"] ?? "5173", 10);
const proxy = { "/api": { target: apiTarget, changeOrigin: false } };

export default defineConfig({
  // Relative base: the built workbench works from any static host or sub-path.
  base: "./",
  build: { target: "es2022", sourcemap: true },
  server: { host, port, strictPort: true, proxy },
  preview: { host, port: port + 1, strictPort: true, proxy },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    // Pure modules run in node; DOM tests opt in with `// @vitest-environment jsdom`.
    environment: "node",
  },
});
