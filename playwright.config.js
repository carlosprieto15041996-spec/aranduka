// Pruebas de humo end-to-end. Levantan la app con una base SQLite temporal.
//   Local:  npm run test:e2e   (antes: npx playwright install chromium)
//   CI:     job "e2e" en .github/workflows/ci.yml
const os = require("os");
const path = require("path");
const { defineConfig } = require("@playwright/test");

const DB = path.join(os.tmpdir(), "aranduka-e2e.db");
const PORT = 8100;

const config = defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global-setup.js",
  timeout: 30000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["github"]] : [["list"]],
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: "on-first-retry",
  },
  webServer: {
    command: `python -m uvicorn api.main:app --port ${PORT}`,
    url: `http://localhost:${PORT}/version`,
    reuseExistingServer: false,
    timeout: 60000,
    env: {
      CONTABILIDAD_DB: DB,
      ARANDUKA_SEGURIDAD_ACTIVA: "1",
      ARANDUKA_CRON_TOKEN: "",
    },
  },
});

module.exports = config;
module.exports.DB = DB;
