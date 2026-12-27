import { defineConfig, devices } from "@playwright/test";

const preview = process.env.SOURCEBOUND_RECORD_BUILD === "1";
const replay = process.env.SOURCEBOUND_E2E_REPLAY === "1";
const address = "127.0.0.1:" + (preview ? 4176 : replay ? 4177 : 4173);
const baseURL = "http://" + address;
export default defineConfig({
  testDir: "./e2e",
  forbidOnly: true,
  grepInvert: replay ? /@live/ : undefined,
  workers: 2,
  use: { baseURL, reducedMotion: "reduce", trace: "retain-on-failure" },
  webServer: {
    command: `node node_modules/serve/build/main.js ${preview ? "dist" : "out"} -l tcp://${address} --no-clipboard`,
    url: baseURL,
    env: { NO_UPDATE_NOTIFIER: "1" },
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 960 } } },
    { name: "phone", use: { ...devices["Pixel 7"], viewport: { width: 390, height: 844 } } },
  ],
});
