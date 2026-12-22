# Architecture Overview

`rqark-tui` is a Textual-based terminal chat client (`rqark-tui` console script) built on `rqark-app` and `rqark-core`: it renders multi-session chat in the terminal, routes user input and streamed events between the UI and the agent engine, and adds terminal-side concerns such as themes, slash commands, image attachments and clipboard support.

## 1. Project Structure

```text
rqark-tui/
├── .gitea/                             # PR template and PyPI publish workflows
├── _docs/image/theme/                  # Theme screenshots used in README.md
├── src/rqark_tui/
│   ├── app.py                          # Entry point: bootstrap config, AgentApp, event wiring
│   └── tui/
│       ├── __init__.py                 # AgentTUI (Textual App)
│       ├── event_handler.py            # Per-session bridge to rqark-app events
│       ├── components/                 # Textual widgets (message pane, input, tabs, status, popups)
│       ├── styles/app.tcss             # Textual CSS using $rq-* theme tokens
│       └── themes/                     # JSON theme palettes (default, eva, matrix, redqueen)
├── tests/                              # pytest suite (asyncio_mode=auto)
├── dist/                               # Locally built artifacts (gitignored)
├── AGENTS.md                           # Agent/contributor rules
├── CONTRIBUTING.md                     # Commit/PR/issue/version/release conventions
├── LICENSE                             # MIT
├── .gitignore                          # Build, environment, cache and secret ignores
├── README.md                           # User documentation
├── pyproject.toml                      # Package metadata, dependencies, tool config
├── uv.lock                             # Locked dependency graph
└── .python-version                     # 3.14
```

## 2. High-Level System Diagram

```text
+-----------------------------------------------------------+
|                        Terminal                           |
|  rqark-tui  (Textual App)                                 |
|                                                           |
|  SessionTabs -> MessagePane(s) -> PopupSelector ->        |
|  ChatInput -> StatusBar        (Splash for empty pane)    |
|                                                           |
|  AgentTUI (src/rqark_tui/tui/__init__.py)                 |
|   - session tabs, drafts, workers, slash commands         |
|   - theme registry (JSON tokens -> $rq-* CSS variables)   |
+-----------+-----------------------+-----------------------+
            |                       |
            | per-session           | startup / settings
            v                       v
+------------------------+   +------------------------------+
| EventHandler           |   | app.py bootstrap             |
| (tui/event_handler.py) |   | - ConfigManager (~/.rqark)   |
| chat / command /       |   | - AgentManager               |
| revert / close         |   | - SessionManager             |
+-----------+------------+   | - SkillLoader, SopManager    |
            |                +--------------+---------------+
            v                               |
+-----------------------------------+       |
| rqark-app (AgentApp)              |       |
| providers, sessions, skills,      |       |
| compaction, agent loop, retries   |       |
+-----------------+-----------------+       |
                  |                         |
                  v                         v
+---------------------------+   +--------------------------+
| LLM providers (OpenAI-    |   | rqark-data-cloud         |
| compatible HTTP APIs,     |   | (optional cloud client)  |
| ordered by priority)      |   | - session transcripts    |
+---------------------------+   | - user settings (theme)  |
                                | - agent defaults (read)  |
                                +--------------------------+

Local disk: ~/.rqark/providers.yml, agents/*.yml, skills/,
            dir_caches.json, sessions/tui/*.jsonl (fallback storage)
```

Data flow:

- `app.py` builds `AgentTUI`, starts a background `bootstrap()` that reads `~/.rqark`, the cloud and the workspace, then wires `EventHandler` per session tab.
- Input goes `ChatInput` -> `AgentTUI` -> `EventHandler` -> `AgentApp`; streamed events come back through `AgentApp` callbacks (`on_think`, `on_content`, `on_tool_calls`, `on_tool_result`, `on_error`, `on_message`, `on_plan`, `on_provider_switched`) into the matching `MessagePane`.
- Each `ChatSession` owns its own pane, worker and transcript, so several sessions stream concurrently.

## 3. Core Components

### 3.1 rqark-tui Entry Point (`src/rqark_tui/app.py`)

- Description: Console script `rqark-tui`; creates `AgentTUI`, runs `bootstrap()` in the background (config, theme settings, agent catalogue, session listing, SOPs, skills), wires the agent event callbacks, drains memory writes on exit.
- Technologies: Python 3.14, asyncio. `app.py` imports `httpx` directly for the client transport passed through to `rqark-app`, without declaring it; it resolves through the dependency tree of `rqark-app`.
- Deployment: Installed via `uv tool install rqark-tui`, `uv add rqark-tui` or `pip install rqark-tui`; executed by the user in a terminal.

### 3.2 AgentTUI (`src/rqark_tui/tui/__init__.py`)

- Description: Textual `App` subclass. Manages session tabs and their drafts, runs chat and command workers, handles slash commands (`/new`, `/close`, `/theme`, `/compact` and delegated commands), restoration of sessions per directory, plan display and selection copying.
- Technologies: Textual, Rich, asyncio workers.
- Deployment: Runs in the user's terminal; layout defined in `tui/styles/app.tcss`.

### 3.3 EventHandler (`src/rqark_tui/tui/event_handler.py`)

- Description: Per-session bridge to `rqark-app`. Implements `chat`, `command`, `revert` and `close`; records streamed content, triggers background title generation, remembers the agent per session.
- Technologies: `rqark-app` APIs (`AgentApp`, `AgentManager`, `ConfigManager`, `compact_messages`), `rqark-core` types.
- Deployment: Instantiated per session tab inside the TUI process.

### 3.4 UI Components (`src/rqark_tui/tui/components/`)

- Description: `MessagePane` (transcript with streaming deltas, collapsed thinking/tool results, copy and revert buttons, mouse selection), `ChatInput` (submission, slash/file popup, macOS modifier handling), `SessionTabs` (tab strip with `+` and close affordance), `PopupSelector` (selector or read-only plan display), `Splash` (wordmark for empty sessions), `StatusBar` (versions, agent, model, cloud badge), `YesNoDialog`, `QuitHandler`, `FileMatcher`.
- Technologies: Textual widgets, Rich renderables, wcwidth, ctypes (macOS modifier state).
- Deployment: Shipped inside the package; no separate deployment.

### 3.5 Theme System (`src/rqark_tui/tui/theme.py`, `tui/themes/*.json`)

- Description: One JSON file per theme defining a fixed set of colour tokens (`bg`, `surface`, `fg`, `accent`, `user`, `agent`, `tool`, `error`, `selection`, `diff_*`, `code_*`, ...). Stylesheets and Python renderers reference token names only. Selection order: explicit name, `RQARK_THEME`, `default`. A selected theme is persisted to the data cloud user setting `tui.theme`.
- Technologies: JSON, Textual theme registration, importlib.resources.
- Deployment: Bundled in the wheel.

### 3.6 Rendering Helpers

- `diff.py`: Detects and colourises unified diffs in tool results; can rebuild patches from `edit_file`/`write_file` arguments.
- `syntax.py`: Maps fence languages to Pygments lexers and builds styles from `code_*` tokens.
- `clipboard.py`: Writes to the OS clipboard through platform programs; optional copy on release via `RQARK_COPY_ON_RELEASE`.
- `image_attach.py`: Parses `@!path` tokens into image attachments (supported suffixes, 5 MiB limit), encoded as data URIs via `rqark-core`.
- `driver.py`: Replaces Textual's Linux input driver with a tolerant UTF-8 decoder.

### 3.7 Agent Engine Dependency (`rqark-app` / `rqark-core`)

- Description: `rqark-tui` is the interface layer only. Provider management, session storage, streaming, compaction and retries come from `rqark-app` and `rqark-core`.
- Technologies: Python libraries published on PyPI (hub and Gitea PyPI).
- Deployment: Installed as package dependencies.

## 4. Data Stores

| Store | Location | Content |
| --- | --- | --- |
| Provider config | `~/.rqark/providers.yml` | Provider list ordered by `priority`; template created if missing |
| Agent definitions | `~/.rqark/agents/*.yml` | One YAML per agent (name, prompts, tools); seeded with three defaults on first run; may contain tool credentials |
| Skills | `~/.rqark/skills/<name>/SKILL.md` | Skill metadata and instructions; name must match directory |
| Directory cache | `~/.rqark/dir_caches.json` | Maps cwd hash to remembered session ids |
| Session transcripts (local) | `~/.rqark/sessions/tui/*.jsonl` | Used when cloud is not configured |
| Session transcripts (cloud) | `rqark-data-cloud` via `CloudStorage` | Used when `cloud.yml` configures a cloud client; source key `TUI` |
| User setting | `rqark-data-cloud` | `tui.theme` |
| Agent default | `rqark-data-cloud` | Read-only for this client; written by `rqark-data-cloud-web-ui` |

No database is owned by this repository. Cloud transport is handled by `rqark-app`'s `RQArkDataCloudClient`.

## 5. External Integrations / APIs

- LLM providers: Any OpenAI-compatible HTTP API configured in `providers.yml` (`api_base`, `api_key`, `model_name`, `priority`, optional sampling fields). Providers rotate automatically on failure; infinite retry inside `app.chat` is intended behaviour.
- `rqark-data-cloud`: Optional cloud client used for session transcripts, reading the per-source default agent and reading/writing the `tui.theme` user setting. Configuration presence is detected by `ConfigManager` (`cloud.yml` per README).
- `rqark-app` / `rqark-core`: Internal libraries providing `AgentApp`, `AgentManager`, `ConfigManager`, `SessionManager`, `SkillLoader`, `SopManager`, `RQArkDataCloudClient`, tools and types.
- PyPI: Package distribution via PyPI Hub and Gitea PyPI (see CI workflows).
- OS clipboard: Platform commands invoked from `clipboard.py` (no network).
- Git forge: Repository hosted on Gitea; GitHub is a mirror synchronising commits and tags, releases created manually (per `AGENTS.md`).

## 6. Deployment & Infrastructure

- Distribution: Python package `rqark-tui` (MIT), built with Hatchling; requires Python >= 3.14.
- Cloud provider: TBD (package is a client; no hosted service owned here).
- CI/CD: Gitea Actions workflows in `.gitea/workflows/`:
  - `pypi.yaml`: on `v*` tag push or manual dispatch, installs uv, Python 3.14, runs `uv build` and publishes to the Gitea PyPI registry with secrets `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`.
  - `pypi-hub.yaml`: same trigger, publishes to PyPI with `PYPI_API_TOKEN`.
  - There is no CI test workflow; checks run locally before pushing (`CONTRIBUTING.md`).
- Monitoring: TBD (no monitoring configuration in the repository).
- Release process: Semantic Versioning, tag `vX.Y.Z` on `main`, pre-release flag, release notes grouped Added/Changed/Fixed/Removed (`CONTRIBUTING.md`).

## 7. Security Considerations

- Authentication: Cloud access is authenticated by `rqark-data-cloud` through the client provided by `rqark-app`; provider API keys are stored in `~/.rqark/providers.yml`. Account identity model: TBD (owned by `rqark-data-cloud`).
- Authorization: Agent tool credentials (e.g. Gitea token) live in `~/.rqark/agents/*.yml`; the default agent is read-only from this client. Cloud storage calls are scoped to the user's account; specific permission model: TBD.
- Data Encryption: In transit, cloud and provider calls use HTTPS (`api_base` URLs); at-rest encryption: TBD.
- Key Security Practices:
  - `~/.rqark` is outside any repository; agent files with credentials should be `chmod 600` (README).
  - `.gitignore` excludes `.rqark`, `.env`, `.pypirc`.
  - Cloud secrets are injected as CI secrets (`REGISTRY_USERNAME`, `REGISTRY_PASSWORD`, `PYPI_API_TOKEN`).
  - The TUI only reads the default agent and never writes it; theme settings are written to user config.
- Local data: Session transcripts may contain conversation content; locally stored as JSONL under `~/.rqark/sessions/tui/` or in the data cloud.

## 8. Development & Testing Environment

- Local setup: `uv sync`; run with `uv run rqark-tui`. Python 3.14 pinned in `.python-version`.
- Testing: pytest (`pytest-asyncio` with `asyncio_mode = "auto"`), `testpaths = ["tests"]`. Tests in `tests/` cover the TUI modules (rendering, input, sessions, themes, events, startup). No test workflow in CI; tests are run locally.
- Code quality tools: ruff (`uv run ruff check --fix`), ty (`uv run ty check --fix`) as primary; pyright and mypy as auxiliary checks. Ruff config: line-length 240, target py314, single quotes, select `E, F, I, N, W`, ignore `E501`; formatting settings are also configured (single quote style, skip magic trailing comma).
- Conventions: No code comments (AGENTS.md); PEP 758 `except A, B:` syntax is valid; merge commits only, no squash merge, no `git revert`; commit/PR/issue/release rules in `CONTRIBUTING.md`.

## 9. Future Considerations / Roadmap

- No roadmap file exists in the repository. TBD.
- Known extensibility points: new themes require only a JSON file; new agents require a YAML file; new skills require a directory with `SKILL.md`; new slash commands are defined in `tui/commands.py`.

## 10. Project Identification

- Project Name: rqark-tui
- Primary Contact/Team: RedQueenArk (author in pyproject.toml)
- License: MIT

## 11. Glossary / Acronyms

- TUI: Terminal User Interface
- SOP: Standard Operating Procedure, user-written slash-invoked prompt documents offered beside built-in commands
- Skill: A directory under `~/.rqark/skills/` with a `SKILL.md`, invoked by `/skill-name` as a pointer (name, description, directory)
- Provider: An OpenAI-compatible LLM endpoint configured in `providers.yml`
- Agent: An LLM persona defined in `~/.rqark/agents/*.yml` (prompts, tools)
- Session: One chat conversation with its own tab, pane, worker and transcript
- Subagent: A delegated agent run whose events carry a non-empty `path` and are rendered inside the `Agent - <id>` block
- Compaction: Summarising a long conversation to reduce context (`/compact`)
- rqark-core: Stateless AI engine library
- rqark-app: Stateful AI engine library wrapping rqark-core
- rqark-data-cloud: Data and account service for the rqark ecosystem
- PyPI Hub: Upstream PyPI registry, as named by the CI workflow
- cwd: Current working directory; hashed to key `dir_caches.json`
- JSONL: JSON Lines, the local session transcript format
