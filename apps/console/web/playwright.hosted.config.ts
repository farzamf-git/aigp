// Playwright config for the hosted specs against a live Console; it refuses to run without the URL and role credentials.
import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.AIGP_CONSOLE_URL;
if (!baseURL?.startsWith("https://") || !process.env.AIGP_CONSOLE_CREDENTIALS_FILE) {
  throw new Error("Hosted validation requires AIGP_CONSOLE_URL and AIGP_CONSOLE_CREDENTIALS_FILE; it cannot skip sign-in.");
}
// AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE is optional: validate_hosted.py sets it only when separation of duties is on (#821).
for (const variable of ["AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE", "AIGP_CONSOLE_IDENTITY_ADMIN_CREDENTIALS_FILE", "AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE", "AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE", "AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE", "AIGP_CONSOLE_OUTPUTS_FILE", "AIGP_CONSOLE_TEST_ACCOUNT"]) {
  if (!process.env[variable]) throw new Error(`Hosted acceptance requires ${variable}; role and expiry checks cannot skip.`);
}
export default defineConfig({
  testDir: "./hosted-e2e",
  workers: 1,
  outputDir: `${process.env.AIGP_CONSOLE_AUDIT_DIR ?? "../../../build/console-ui-audit"}/hosted-artifacts`,
  retries: 0,
  timeout: 900_000,
  expect: { timeout: 30_000 },
  reporter: [["list"], ["json", { outputFile: process.env.AIGP_CONSOLE_TEST_REPORT ?? "test-results/hosted.json" }]],
  use: { baseURL, ...devices["Desktop Chrome"], actionTimeout: 30_000, navigationTimeout: 30_000, trace: "off", screenshot: "off", video: "off", launchOptions: { channel: "chrome" } },
});
