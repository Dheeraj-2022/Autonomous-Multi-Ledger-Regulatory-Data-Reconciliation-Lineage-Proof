import { defineConfig } from "vitest/config";

// Relative base: the built workbench works from any static host or sub-path.
// JSX settings (react-jsx + preact import source) come from tsconfig.json.
export default defineConfig({
  base: "./",
  build: { target: "es2022", sourcemap: true },
  test: { include: ["src/**/*.test.ts"], environment: "node" },
});
