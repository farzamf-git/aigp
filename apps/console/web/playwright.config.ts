// Playwright config for the local e2e specs: a controlled API and web server on test ports, audit output under build/.
import { defineConfig, devices } from "@playwright/test";

const auditDirectory = process.env.AIGP_CONSOLE_AUDIT_DIR ?? "../../../build/console-ui-audit";
function testPort(name: string, fallback: number) {
  const value = process.env[name] ?? String(fallback);
  if (!/^\d+$/.test(value) || Number(value) < 1024 || Number(value) > 65535)
    throw new Error(`${name} must be an unprivileged port between 1024 and 65535.`);
  return Number(value);
}
const apiPort = testPort("AIGP_CONSOLE_E2E_API_PORT", 8088);
const webPort = testPort("AIGP_CONSOLE_E2E_WEB_PORT", 5274);
if (apiPort === webPort) throw new Error("Controlled API and web servers must use distinct ports.");

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  workers: 2,
  outputDir: `${auditDirectory}/local-artifacts`,
  retries: 0,
  reporter: [["list"], ["json", { outputFile: `${auditDirectory}/local-browser-report.json` }]],
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    trace: "retain-on-failure",
    launchOptions: process.env.CI ? {} : { channel: "chrome" }
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "narrow", use: { ...devices["Pixel 5"] } }
  ],
  webServer: [
    {
      command: `cd ../../.. && AIGP_CONSOLE_PORT=${apiPort} AIGP_CONSOLE_ADOPTION_FACTORY=aigp_console_api.providers.aws.reference:adoption_factory uv run --no-sync aigp-console-api`,
      // Local e2e only: header-trusted development auth on 127.0.0.1. playwright.hosted.config.ts never sets it.
      env: { AIGP_CONSOLE_AUTH_MODE: "development" },
      url: `http://127.0.0.1:${apiPort}/healthz`,
      reuseExistingServer: false,
      timeout: 120_000
    },
    {
      command: `AIGP_CONSOLE_API_ORIGIN=http://127.0.0.1:${apiPort} npm run dev -- --host 127.0.0.1 --port ${webPort} --strictPort`,
      url: `http://127.0.0.1:${webPort}`,
      reuseExistingServer: false,
      timeout: 120_000
    }
  ]
});
