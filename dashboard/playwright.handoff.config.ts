import {defineConfig} from '@playwright/test';
export default defineConfig({
 testDir:'./tests',testMatch:process.env.TESTFORGE_NATIVE_REPLAY_CONTROL==='1'
  ? /presentation-repair\.spec\.ts/
  : process.env.TESTFORGE_HANDOFF_REGRESSION==='1'
  ? /cli-handoff\.spec\.ts|frontend-console\.spec\.ts|frontend-offline\.spec\.ts|frontend-checks\.spec\.ts|record-identity\.spec\.ts|diff-and-status\.spec\.ts/
  : /cli-handoff\.spec\.ts/,workers:1,retries:0,
 use:{baseURL:'http://127.0.0.1:3000',headless:true,trace:'retain-on-failure'},
 // Real API/UI are explicitly started by the handoff procedure, not mocked here.
});
