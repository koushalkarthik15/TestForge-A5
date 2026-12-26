# TestForge dashboard

Desktop dashboard for stored evidence, with a dark sidebar and light content.
The browser uses the local versioned API. It never calls a model provider.

From the TestForge root, in WSL Ubuntu:

```bash
export PATH="$PWD/.tools/node-v24.22.2-linux-x64/bin:$PATH"
# Terminal 1 — browse preserved evidence; no target execution:
.venv/bin/python -m testforge.cli serve --runs artifacts/day4-showcase --port 8000
# Terminal 2 — use the same PATH setup, then:
TESTFORGE_API_PORT=8000 npm --prefix dashboard run build
npm --prefix dashboard run start
```

**Port configuration is baked into the build:** changing TESTFORGE_API_PORT
requires rebuilding before starting the website. CLI result-link environment
variables and the normal CLI-to-web flow are documented in
[local showcase run notes](../docs/evaluation/LOCAL_SHOWCASE_COMMANDS.md).

Open http://127.0.0.1:3000. Routes are `/`, `/runs/[id]`,
`/runs/[id]/functions/[fid]` and `/about`. Function IDs are encoded as one path
segment. The run page contains the specified sidebar views; Back preserves view
and replay selection. A function-level evidence drawer copies its real local
CLI explain command. Run-wide observations without a function ID explain why
no CLI command is available.

Mode and execution badges come from the stored run. Replay displays zero actual
provider requests while retaining the recorded logical-call counters. The source
statement distinguishes replay from live-recorded proof-of-concept evidence.
The UI can start only replay, and only if the API was configured with a target
and its compatible recording cache. The browse-only command above cannot start
work. New target execution still needs the existing Docker setup; browsing does
not. Live runs remain CLI-only and are outside this UI milestone.

Offline means Internet access can be off while both local servers remain running.
There is no service worker or standalone/serverless offline application cache.
System and monospace fallback fonts work without font downloads.

## Checks

Existing local Node/browser setup is used; new installations use `npm ci` with
the lockfile. The UI adds the pinned Lucide dependency required by the spec.

```bash
export PATH="$PWD/.tools/node-v24.22.2-linux-x64/bin:$PATH"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.tools/playwright"
export LD_LIBRARY_PATH="$PWD/.tools/browser-libs/root/usr/lib/x86_64-linux-gnu"
npm --prefix dashboard run lint
npm --prefix dashboard run typecheck
npm --prefix dashboard run test:frontend
```

`test:frontend` manages a browse-only API on port 8012 and a development UI on
3012. It uses one browser worker, refuses to reuse an unrelated server, and stops
its servers afterwards. Default data is the saved three-function replay. No
pipeline, mutation or provider call is started. Loopback server/browser permissions
are needed in a restricted agent environment.

To check humanize's aggregate comparison:

```bash
TESTFORGE_EVIDENCE_ROOT=artifacts/day4-humanize-corrected-evaluation \
TESTFORGE_CONSOLE_AGGREGATE=1 npm --prefix dashboard run test:frontend
```

To check the separately stored humanize function page:

```bash
TESTFORGE_EVIDENCE_ROOT=artifacts/day4-humanize-corrected-evaluation/repeat-0/TF/generation \
TESTFORGE_STORY_FUNCTION=ordinal npm --prefix dashboard run test:frontend
```

Checks specific to a four-attempt demo, generated diffs or Replay are explicitly
skipped when that stored case has no corresponding evidence. Full backend checks
remain `.venv/bin/python scripts/verify.py`. The real Docker start/replay test is
still opt-in and is not part of these read-only UI checks.

API schema and compatibility: `docs/reports/api_schema_update.md` and
`docs/decisions/D31-api-schema-contract-proposal.md`. UI reports are under
`docs/reports/frontend_step_*.md`.

After a verification build (`TESTFORGE_UI_DIST_DIR=.next-verification`), set
`TESTFORGE_UI_PRODUCTION=1` for `test:frontend` to smoke-test the production server
instead of the development server. The build must use the same API port as the
suite (8012 by default). These checks use only saved data.
