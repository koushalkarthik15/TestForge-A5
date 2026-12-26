import {defineConfig} from '@playwright/test';
import {resolve} from 'node:path';
const port=Number(process.env.TESTFORGE_API_PORT ?? '8012');
if(!Number.isInteger(port)||port<1||port>65535)throw new Error('Invalid API port');
const root=process.env.TESTFORGE_EVIDENCE_ROOT ?? 'artifacts/day4-native-ui/182af5cd78d74010b5c2aa170dc39fd2';
const quote=(value:string)=>"'"+value.replaceAll("'","'\"'\"'")+"'";
export default defineConfig({
 testDir:'./tests',testMatch:/frontend-console\.spec\.ts|frontend-offline\.spec\.ts|frontend-checks\.spec\.ts|record-identity\.spec\.ts|diff-and-status\.spec\.ts|redesign\.spec\.ts/,
 workers:1,retries:0,use:{baseURL:'http://127.0.0.1:3012',headless:true,trace:'retain-on-failure'},
 webServer:[
  {cwd:resolve(__dirname,'..'),command:`.venv/bin/python -m testforge.cli serve --runs ${quote(root)} --port ${port}`,url:`http://127.0.0.1:${port}/runs`,reuseExistingServer:false,timeout:30000},
  {cwd:__dirname,command:process.env.TESTFORGE_UI_PRODUCTION==='1'?'npm run start -- --port 3012':'npm run dev -- --port 3012',url:'http://127.0.0.1:3012',reuseExistingServer:false,timeout:120000,
   env:{TESTFORGE_API_PORT:String(port),TESTFORGE_UI_DIST_DIR:'.next-verification'}},
 ],
});
