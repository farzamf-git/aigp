import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import nodeProcess from "node:process";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/v1": nodeProcess.env.AIGP_CONSOLE_API_ORIGIN ?? "http://127.0.0.1:8080",
      "/healthz": nodeProcess.env.AIGP_CONSOLE_API_ORIGIN ?? "http://127.0.0.1:8080"
    }
  },
  build: {
    sourcemap: true,
    target: "es2022"
  },
  test: {
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
    setupFiles: ["src/testSetup.ts"],
    // F9.4: random order exposes tests that depend on another test's state; the seed is printed.
    sequence: { shuffle: true }
  }
});
