## Codex MCP Workflow

`agent-system/` is designed to be imported as a read-only submodule. It only contains the orchestration code plus framework specs and expects the host project (the repo root) to provide all task-specific artifacts (requirements, test plans, generated code, etc.). The Python runner wires the OpenAI **agents** SDK into the Codex CLI’s MCP server, handles environment setup (proxy, TLS, tracing), and streams Codex events while the host project files are created or updated.

### Project Layout

```
repo-root/
├── agent-system/          # submodule: codex_mcp.py, shared specs, tooling
│   └── spec/
├── AGENT_TASKS.md         # host-provided task breakdown
├── REQUIREMENTS.md        # host-provided product goals
├── TEST.md                # host-provided acceptance checks
├── backend/               # generated backend outputs live here
├── frontend/              # generated frontend outputs live here
├── design/                # AI-generated UX docs (design_spec.md, wireframe.md, ...)
└── tests/                 # smoke scripts + test plans
```

Run orchestration from the project root so Codex writes into the host folders (the `.agent/` directory is reserved for transient run artifacts and should remain git-ignored; persistent documentation belongs under `agent-information/`):

```bash
source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py
```

### Prerequisites

1. **Python 3.11+** (the repo was bootstrapped with 3.12) and `virtualenv`.
2. **Node.js + npm** so `npx codex …` can download the Codex CLI (or install it globally: `npm install -g @openai/codex`).
3. An **Arm OpenAI proxy API key** plus the CA bundle path exposed by IT.
4. Access to edit `~/.codex/config.toml`.

### One-time Setup

1. Clone this repo, `cd agent-system`, and create a virtual environment scoped to the submodule directory:
   ```bash
   cd agent-system
   python -m venv .venv
   source .venv/bin/activate
   pip install --upgrade pip
   pip install -r requirements.txt
   pip install -e .
   ```
   The requirements file keeps the runner and helper tooling in sync (OpenAI `agents`, `mcp`, `httpx`, `aiohttp`, `python-dotenv`, etc.), so re-run it whenever this submodule is updated. The editable install (`pip install -e .`) registers the lightweight `agent_system` package so `python -m agent_system.cli …` works without leaving stray shim files in the host project. Set `AGENT_SYSTEM_CODEX_MODEL` (defaults to `gpt-5.1-codex`) before running if you need to pin Codex to a specific GPT‑5 variant.
2. Create a `.env` file with your proxy settings (sample):
   ```
   OPENAI_BASE_URL=https://openai-api-proxy.geo.arm.com/api/providers/openai/v1
   OPENAI_API_KEY=pk-XXXXXXXXXXXXXXXXXXXXXXXX
   OPENAI_CA_BUNDLE=/path/to/ARM-Enterprise-PKI-Root-CA.pem
   ```
   The script auto-loads this file and exports the right combo of `OPENAI_*`, `REQUESTS_CA_BUNDLE`, and `NODE_EXTRA_CA_CERTS`.
3. Configure Codex to use the Arm proxy by editing `~/.codex/config.toml` (key fields shown below). Also disable the default LLDB MCP entry since it cannot start in this setup:
   ```toml
   model_provider = "arm_proxy"
   disable_response_storage = true

   [model_providers.arm_proxy]
   name = "openai"
   base_url = "https://openai-api-proxy.geo.arm.com/api/providers/openai/v1"
   wire_api = "responses"
   env_key  = "OPENAI_API_KEY"

   [mcp_servers.lldb]
   enabled = false
   ```
4. Ensure the Arm root certificate is installed in your OS trust store. If not, run the official helper script inside your virtual environment to append the cert to `certifi`:
   ```bash
   curl -sSfL https://artifactory.arm.com/artifactory/vault.pki/ent-pki/helpers/python/certifi-install-root.sh | sh
   ```
   (See `confluence-info.md` for background.) Afterwards, point `OPENAI_CA_BUNDLE` (and `NODE_EXTRA_CA_CERTS`) at the installed PEM if needed.

### Running the Agents

- **Required invocation (no timeouts)**  
  Activate the managed virtual environment and run the orchestrator from the repo root without wrapping it in a shell `timeout` (or any CLI that imposes its own execution limit):  
  ```bash
  source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py
  ```  
  Codex already enforces its own `command_timeout_ms` via `~/.codex/config.toml`; adding an external timeout can kill the workflow mid-iteration, leaving FixPlans and dashboards incomplete. Keep the session open until the agents finish or explicitly stop the process. (A helper script still exists at `agent-system/RUN-AGENT-SYSTEM.sh`, but it simply wraps the command above.)

0. In the project root, create (or update) `AGENT-TASK.md` with the incremental feature/fix you want added to the existing codebase. Each time you have new work, edit this file and rerun the workflow; the agents treat it as instructions to extend the current project rather than rebuild it.
1. The runner automatically refreshes the bootstrap/knowledge catalog before every workflow so MaintenanceAgent always sees up-to-date context. You can still run it manually (or ask Codex to) when you want to inspect the artifacts yourself. The bootstrapper respects `.gitignore`, so only tracked/intended files are documented:
   ```bash
   python agent-system/bootstrap_project.py
   ```
   This generates `agent-information/bootstrap/project_profile.json`, `agent-information/bootstrap/context_index.json`, `agent-information/docs/bootstrap-report.md`, and a mirrored tree under `agent-information/docs/source/` containing prompt files (`README.prompt.md` for directories plus `<filename>.prompt.md` for every tracked file). When you later use Codex CLI or the Codex VS Code extension, feed these prompts to generate the human-readable README files for each directory and file. Commit the entire `agent-information/` directory so all contributors share the same context snapshot.
   _Need to skip the automatic refresh (e.g., during CI dry runs)? Set `AGENT_SYSTEM_AUTO_BOOTSTRAP=0` before running `codex_mcp.py`._
2. From the project root, run:
   ```bash
   source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py
   ```
   (If you keep the same shell open for repeated runs, activate once and re-run only the `AGENT_SYSTEM_VERBOSE_LOGGING=1 python …` portion as needed.) The runner will:
   - Load `.env`, configure the OpenAI SDK to hit the proxy, and disable tracing.
   - Patch the MCP schema so Codex’s custom `codex/event` notifications are accepted.
   - Scan tests/tooling to auto-register command requirements (e.g., `node`, `npm`, `npx`, `playwright`, `jq`) in `.agent/system_requirements.json` and fail fast if they’re missing.
   - Spawn `npx codex mcp-server` with the proxy-aware environment and stream Codex events to the terminal (look for `[Codex MCP] …` lines).
   - Require every role agent (Project Manager, Designer, Frontend, Backend, Tester) to append a status marker like `<<AGENT_STATUS{"agent":"Tester","stage":"testing","status":"fail","findings":[...] }>>` at the end of its response so the orchestrator can ingest structured findings automatically.
3. Watch the live log to follow Codex’s reasoning, commands, patch applications, and final summary. When the run finishes, inspect `frontend/`, `backend`, `design`, and `tests` for updated artifacts. Deactivate the virtual environment (`deactivate`) if you no longer need it in the current shell.

#### Live dashboard & human approvals

- The orchestrator now brings up a lightweight dashboard at `http://$AGENT_SYSTEM_DASHBOARD_HOST:$AGENT_SYSTEM_DASHBOARD_PORT` (defaults to `127.0.0.1:8765`) as soon as `codex_mcp.py` starts. It streams the same `[Codex MCP]` log entries plus a list of pending approvals so you can supervise the workflow without tailing the terminal.
- When the dashboard server starts you’ll see `[Dashboard] Live stream available at http://127.0.0.1:8765` logged in the terminal—open that URL in a browser to watch the run in real time. Update the layout/UX by editing `agent-system/agent-dashboard-template.html`; the server loads that file on demand instead of a baked-in HTML blob.
- Whenever Codex emits an `elicitation/create` request (e.g., before `apply_patch`), the MCP client registers it under `.agent/approvals/pending.json`, appends a record to `.agent/logs/approvals.jsonl`, and pauses the queue until you either accept, decline, or cancel the change. Use the dashboard buttons or the CLI helper:
  ```bash
  python -m agent_system.cli approvals --list
  python -m agent_system.cli approvals --accept <approval_id> [--note "..."]
  python -m agent_system.cli approvals --decline <approval_id>
  python -m agent_system.cli approvals --cancel <approval_id>
  ```
  The CLI simply calls the local dashboard API, so it works over SSH or inside tmux as long as the orchestrator is running.
- Tune the listener with `AGENT_SYSTEM_DASHBOARD_HOST` / `AGENT_SYSTEM_DASHBOARD_PORT` (e.g., bind to `0.0.0.0` inside a devcontainer). By default the workflow waits indefinitely for a decision (`AGENT_APPROVAL_TIMEOUT_SECONDS=0`); set it to a positive number if you want unattended runs to auto-cancel after N seconds.
- Every approval decision echoes to the dashboard stream and the JSONL log (including `codex_event_id` / `codex_mcp_tool_call_id`) so you can correlate actions with Codex telemetry or rerun decisions later if needed.

### Fix Planner Loopbacks

- Whenever post-run checks fail (tests/test.sh or downstream agents emit regressions), the runner now captures the failure log, invokes a dedicated FixPlanner agent to propose a JSON plan, routes it through FixPlanReview, and—when risk warrants—SafetyApproval before re-queuing the workflow.  
- Approved plans are stored under `.agent/fixplans/` and summarized back into the next Codex iteration, ensuring CodeGeneration works from a scoped, reviewed plan rather than guessing fixes.  
- If SafetyApproval rejects a plan, the run halts immediately with the decision logged so a human can intervene.

### Adding More Work Later

When you have another feature or fix to add:

1. Update `AGENT-TASK.md` with the new incremental request (leave prior files untouched—the agents will read the existing repo to understand current state).
2. Rerun `python agent-system/bootstrap_project.py` if you want fresh context snapshots and prompt files ahead of time (the orchestrator will refresh automatically, but manual runs help when you need to review the artifacts yourself).
3. Re-run `source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py`. The Project Manager regenerates REQUIREMENTS.md / AGENT_TASKS.md / TEST.md for the new task and hands off to the other roles, treating the codebase as cumulative rather than a clean slate.

### Troubleshooting

- **`APIConnectionError: nodename nor servname provided`** — the proxy host can’t be resolved. Confirm you’re on the right network/VPN and the CA bundle path is valid.
- **`Invalid API key` tracing warnings** — ensure `OPENAI_AGENTS_DISABLE_TRACING=true` is set before importing `agents` (already done in `codex_mcp.py`). For Codex itself, the script also exports `OTEL_SDK_DISABLED=true`.
- **LLDB MCP failures** — keep `[mcp_servers.lldb].enabled = false` unless you have a local MCP-compatible debugger running.
- **Need quieter/noisier logs** — tweak `_log_codex_messages()` in `codex_mcp.py` to filter or enrich the events emitted by Codex.
- **Structured status logs** — set `AGENT_SYSTEM_VERBOSE_LOGGING=1` to forward the `agent_system` logger to stdout. Regardless of verbosity, every run appends structured JSON status entries to `.agent/logs/agent_status.jsonl`, so FixPlanner and telemetry tooling can parse per-agent findings without scraping free-form text.

### Testing the agent system

Unit tests live under `agent-system/tests/` and cover the bootstrapper plus the governance plumbing (FixPlanner, dependency discovery, safety guards, etc.). Run them from the repo root:

```bash
pytest agent-system/tests
```

The suite sets `AGENT_SYSTEM_TEST_MODE=1` automatically, so no network access or Codex credentials are required.

### Framework-aware validation

During startup the runner inspects the host project for common frameworks:

- **Angular**: detected via `angular.json` or `@angular/*` dependencies. Commands `npm run lint`, `npm test -- --watch=false`, and `npm run build` are auto-registered.
- **Django**: detected via `manage.py` / `requirements.txt`. Commands `python manage.py check`, `python manage.py test`, and `python manage.py migrate --check --noinput` are enforced.

Detected commands are logged to `.agent/framework_commands.json`, required CLIs are appended to `.agent/system_requirements.json`, and each command’s stdout/stderr is captured under `.agent/logs/framework/`. Any failure triggers the FixPlan → FixPlanReview → SafetyApproval loop before another iteration proceeds.

### Invocation shortcuts

- **Terminal / CI / Codex:** `source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py`
- **VS Code Codex extension:** open the repo and instruct it to run `source agent-system/.venv/bin/activate && AGENT_SYSTEM_VERBOSE_LOGGING=1 python agent-system/codex_mcp.py`.
