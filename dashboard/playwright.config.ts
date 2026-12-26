import { defineConfig } from '@playwright/test';
const port = Number(process.env.TESTFORGE_UI_PORT ?? 3000);
if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid test port');
export default defineConfig({
  testDir: './tests', workers: 1, retries: 0,
  use: { baseURL: `http://127.0.0.1:${port}`, headless: true, trace: 'retain-on-failure' },
  webServer: {
    command: `npm run start -- --port ${port}`, url: `http://127.0.0.1:${port}`, reuseExistingServer: false,
    timeout: 30000,
  },
});
