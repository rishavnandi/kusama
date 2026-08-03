import { defineConfig, devices } from "@playwright/test"

const isCI = Boolean(process.env.CI)

export default defineConfig({
  testDir: "./tests",
  fullyParallel: true,
  reporter: "line",
  expect: {
    timeout: isCI ? 15_000 : 5_000,
  },
  use: {
    baseURL: "http://127.0.0.1:3000",
    channel: isCI ? undefined : "chrome",
    screenshot: "only-on-failure",
    storageState: process.env.KUSAMA_E2E_STORAGE_STATE,
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    {
      name: "mobile",
      use: { ...devices["iPhone 13"], browserName: "chromium" },
    },
  ],
  webServer: {
    command: isCI ? "bun run start" : "bun run dev",
    url: "http://127.0.0.1:3000",
    reuseExistingServer: !isCI,
    timeout: 120_000,
  },
})
