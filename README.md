<p align="center"><img src="docs/QuilrIcons/logo_128x128.png" width="96" alt="Quilr AI"></p>

<h1 align="center">Gateway Labs</h1>
<p align="center"><b>A portable test lab for the Quilr AI LLM Gateway</b><br><i>Quilr AI | Adapt AI Securely</i></p>

Gateway Labs runs 57 test missions (45 baseline + 12 variants) against **your own [Quilr AI LLM Gateway](https://docs.quilrai.dev/llm-gateway) tenant** and scores every response against the documented behaviour. It covers topic and alias routing, tool control, token limits, per-agent caps, conversation compaction, hallucination detection, the Guardian agent and model visibility.

Everything runs in Docker on macOS, Linux or Windows. The lab model nodes are published to Quilr AI through Cloudflare quick tunnels, so you don't need inbound ports, a public IP or anything installed on the host besides Docker.

<p align="center"><img src="docs/shot-home.png" width="860" alt="Mission Control"></p>

## Quick start

```bash
git clone https://github.com/<your-account>/gateway-labs.git
cd gateway-labs
./lab.sh doctor      # check Docker, ports and network
./lab.sh up          # generate secrets, build, start, print tunnel URLs + provider info
```

Windows PowerShell: `.\lab.ps1 doctor` and `.\lab.ps1 up` (if scripts are blocked: `powershell -ExecutionPolicy Bypass -File .\lab.ps1 up`).

Then open http://localhost:8080, enter the access code printed by `up`, and follow [Part 3](#5-part-3---configure-the-quilr-ai-platform-step-by-step) to configure Quilr AI. A printable copy of this guide is in [docs/Quilr-AI-Gateway-Labs-Lab-Guide.pdf](docs/Quilr-AI-Gateway-Labs-Lab-Guide.pdf).

## Repository layout

| Path | Contents |
|---|---|
| `lab.sh` / `lab.ps1` | Helper for bash (macOS, Linux, WSL, Git Bash) and PowerShell (Windows) |
| `docker-compose.yml` | Model nodes, agent, frontend, Cloudflare tunnels, self-test simulator (profile `selftest`) |
| `.env.example` | Template for `.env` (secrets and ports); `.env` is generated on first run and git-ignored |
| `services/model/` | Deterministic mock model nodes (OpenAI-compatible) with model taps and chaos control |
| `services/agent/` | Test-runner agent, missions (`scenarios.py`), Quilr AI baseline (`quilr_baseline.json`), linter, self-test |
| `services/frontend/` | Web UI (nginx + vanilla JS) |
| `services/gateway/` | Gateway simulator used only by `./lab.sh selftest` |
| `docs/` | Lab guide (PDF + Markdown), its generator and screenshots |

## Contents

- [1.  Overview](#1-overview)
- [2.  Prerequisites](#2-prerequisites)
- [3.  Part 1 - Lab Architecture](#3-part-1---lab-architecture)
- [4.  Part 2 - Install and Launch](#4-part-2---install-and-launch)
- [5.  Part 3 - Configure the Quilr AI Platform](#5-part-3---configure-the-quilr-ai-platform-step-by-step)
- [6.  Part 4 - Navigating the Lab UI](#6-part-4---navigating-the-lab-ui)
- [7.  Part 5 - Running the Labs (LAB-01 to LAB-09)](#7-part-5---running-the-labs-lab-01-to-lab-09)
- [8.  Part 6 - Playground, Chaos and Test Suite](#8-part-6---playground-chaos-and-test-suite)
- [9.  Key Fields and Reference](#9-key-fields-and-reference)
- [10. Validation and Testing](#10-validation-and-testing)
- [11. Troubleshooting](#11-troubleshooting)
- [12. Summary](#12-summary)

## 1. Overview

Gateway Labs is a test range for the Quilr AI LLM Gateway. Every mission is sent to your own Quilr AI LLM Gateway tenant. Quilr AI applies your policies and routes the traffic to three lab model nodes, which run in Docker on your workstation and are reachable through Cloudflare quick tunnels. A futuristic web UI animates each request and gives a PASS / FAIL verdict against the documented Quilr AI behaviour.

Because the gateway is a managed service, the lab observes it from both sides:

- Client side - the HTTP status, error.code and the x-quilr-* / RateLimit headers that Quilr AI returns.
- Provider side - model taps. Each lab model node records exactly what Quilr AI forwarded to it: compaction summaries, Guardian steering instructions, corrective retries, failover attempts and answers that Quilr AI blocked afterwards.

Controls covered by this guide:

- LAB-01  Topic Routing - Route conversations by what the request is about
- LAB-02  Alias Routing - Model aliases, weighted splits, pinning and failover
- LAB-03  Tool Control - Detect and block specific tool calls
- LAB-04  Token Limits - Per-request token caps, rate and token-per-minute limits
- LAB-05  Agent Caps - Budgets, model lists and access rules per agent
- LAB-06  Conversation Compaction - Summarise long histories before they reach the model
- LAB-07  Hallucination Detection - Score responses for unsupported claims
- LAB-08  Guardian Agent - Task adherence and dependency-safety coding helpers
- LAB-09  Model Visibility - Control what /v1/models lists - without blocking calls

> [!NOTE]
> The lab ships with 57 missions: 45 baseline missions that run against the lab baseline configuration, and 12 variants that need a temporary change in the Quilr AI console. Together they form a regression suite for gateway policy changes.

## 2. Prerequisites

| Requirement | Details |
|---|---|
| Quilr AI tenant | LLM Gateway enabled, with admin rights to add providers, create apps and edit controls (Policy Engine). |
| Quilr AI app keys | One sk-quilr-... key for app gateway-labs-core and one for gateway-labs-protect (created in Part 3). |
| Operating system | macOS (Intel or Apple silicon), Linux (x86_64 or arm64) or Windows 10/11. All images are multi-architecture. |
| Docker | Docker Desktop (macOS/Windows, WSL 2 backend on Windows) or Docker Engine 24+ on Linux, with Compose v2 (docker compose). About 2 GB of free disk space. |
| Shell | bash for ./lab.sh (macOS, Linux, WSL, Git Bash) or PowerShell 5.1+ for .\lab.ps1 (Windows). Nothing else is installed on the host: Python, Node and cloudflared all run in containers. |
| Git | To clone the repository (or download the ZIP from GitHub). |
| Network access | Outbound HTTPS (443) to Docker Hub, PyPI, *.trycloudflare.com and your Quilr AI region. No inbound ports or firewall changes are needed. |
| Free local ports | 8080 (UI), 8100 (agent), 8301-8303 (model nodes), all bound to 127.0.0.1. Every port can be changed in .env. |
| Browser | A recent Chrome, Edge, Firefox or Safari. |

## 3. Part 1 - Lab Architecture

The lab runs five application containers and five Cloudflare tunnel containers. The Quilr AI LLM Gateway is your tenant in the Quilr AI cloud.

| Component | Role | Local port |
|---|---|---|
| frontend | Web UI (nginx). Proxies /api to the agent. | 8080 |
| agent | Test-runner AI agent: sends missions to Quilr AI, runs a tool-calling loop with mock tools, reads model taps, scores. | 8100 |
| model-alpha | Precise model node (provider alpha_primary): aurora-large, aurora-mini. | 8301 |
| model-beta | Coder model node (beta_primary): nebula-pro, nebula-pro-2025-06-01, nebula-code. | 8302 |
| model-gamma | Dreamer model node (gamma_local): halo-7b, halo-7b-preview. Confidently fabricates facts. | 8303 |
| tunnel-* | cloudflared quick tunnel for frontend, agent and the three model nodes. | - |
| Quilr AI LLM Gateway | Your tenant: https://guardrails.<region>.quilr.ai/openai_compatible/v1 | - |

### Request flow

```
Browser UI --> agent (/api) --HTTPS--> Quilr AI LLM Gateway (your tenant)
                  |                              |
                  |                              +--HTTPS (tunnels)--> model-alpha | model-beta | model-gamma
                  |                                                          |
                  +------- model taps + chaos (internal Docker network) -----+

Inferred pipeline shown in the UI:
AUTH > AGENT ID > ACCESS > ROUTER > MODEL ACL > LIMITS > QUOTAS > TOOLS (request)
> GUARDIAN > COMPACT > UPSTREAM (failover) > TOOLS (response) > DEPS > HALLUC > METER
```

### Mock model behaviour

The model nodes are deterministic so every mission is repeatable. They emit tool calls when the prompt says "use tool <name> {json}", summarise conversations when Quilr AI asks for a compaction summary, write dependency manifests with known-vulnerable pins until the gateway asks for a correction, follow steering instructions, and (halo-7b) fabricate figures, people and citations. Any node can be put into chaos mode (HTTP 500, 429 or timeout) so that Quilr AI fails over for real.

### Two Quilr AI apps

| App | Used by | Settings |
|---|---|---|
| gateway-labs-core | LAB-01 to LAB-06, LAB-09 | Routing, tool controls, limits, budgets, compaction, visibility. Guardian OFF, hallucination OFF. |
| gateway-labs-protect | LAB-07, LAB-08 | Hallucination protection Block @ 0.8 and the Guardian agent ON. Same three providers. |

> [!NOTE]
> Separate apps keep Guardian steering and hallucination blocking from changing the outcome of the routing, tool and limit missions. If you only set the core key, the protect labs fall back to it.

## 4. Part 2 - Install and Launch

The lab is fully self-contained: everything runs in Docker, secrets are generated on first start, and no path, port or hostname is tied to a particular machine. The same steps work on macOS, Linux and Windows.

### Step 1: Get the code

```
git clone https://github.com/<your-account>/gateway-labs.git
cd gateway-labs
```

Alternatively download the ZIP from GitHub (Code > Download ZIP) and extract it. On Windows, clone into a path without special characters and keep the default line-ending settings: .gitattributes makes sure the shell scripts keep LF endings.

### Step 2: Check the machine

| Platform | Command |
|---|---|
| macOS / Linux / WSL / Git Bash | ./lab.sh doctor |
| Windows PowerShell | .\lab.ps1 doctor   (if scripts are blocked: powershell -ExecutionPolicy Bypass -File .\lab.ps1 doctor) |

doctor checks Docker, Compose v2, free ports, outbound HTTPS to Cloudflare and that your Quilr AI region is reachable. If a port is taken, set the matching *_PORT variable in .env (see Step 4).

### Step 3: Start the lab

1. Open a terminal in the repository folder.
2. Run ./lab.sh up (Windows PowerShell: .\lab.ps1 up). On first run it creates .env with fresh random secrets, builds the images and starts all containers. The first build takes 2-4 minutes.
3. The script waits until all five Cloudflare tunnels are up, then prints the local URL, the tunnel URLs, the access code and the provider registration table.

```
$ ./lab.sh up
Local:   http://localhost:8080
frontend     https://example-frontend-words.trycloudflare.com
agent        https://example-agent-words.trycloudflare.com
model-alpha  https://example-alpha-words.trycloudflare.com
model-beta   https://example-beta-words.trycloudflare.com
model-gamma  https://example-gamma-words.trycloudflare.com
Access code: Xk3pQ9vL2m

label          base URL                                               models
alpha_primary  https://example-alpha-words.trycloudflare.com/v1  aurora-large, aurora-mini
beta_primary   https://example-beta-words.trycloudflare.com/v1   nebula-pro, ...
gamma_local    https://example-gamma-words.trycloudflare.com/v1  halo-7b, halo-7b-preview
API key for all three: sk-model-...
```

> [!NOTE]
> Quick-tunnel URLs are random and change whenever the tunnel containers restart. Run ./lab.sh providers to print them again, and update the provider base URLs in Quilr AI when they change.

### Step 4: Review the generated settings (.env)

| Variable (.env) | Purpose |
|---|---|
| LAB_ACCESS_CODE | Code the UI asks for. Required because the UI and agent are public through tunnels. |
| MODEL_API_KEY | Bearer key Quilr AI must send to the model nodes. Enter it as the provider API key in Quilr AI. |
| ADMIN_TOKEN | Shared token between the agent and the model nodes (chaos control and model taps). |
| QUILR_BASE_URL | Your Quilr AI region, e.g. https://guardrails.us.quilr.ai (can also be set in the UI). |
| QUILR_API_KEY / QUILR_API_KEY_PROTECT | Keys of the core and protect apps (optional here; can be set in the UI). |
| LAB_API_KEY | Only used by ./lab.sh selftest (bundled harness simulator). |
| FRONTEND_PORT | Local UI port (default 8080). |
| AGENT_PORT, MODEL_*_PORT, GATEWAY_PORT | Other host ports (8100, 8301-8303, 8200). Change them if they clash; all are bound to 127.0.0.1. |
| CLOUDFLARED_TAG | cloudflared image tag (default latest). Pin it for reproducible runs. |

> [!NOTE]
> .env is created from .env.example, is listed in .gitignore and is never committed. To move the lab to another machine, clone the repository there and run ./lab.sh up: it generates new secrets. Copy .env as well only if you want to keep the same access code and model key.

### Step 5: Optional harness self-test

./lab.sh selftest starts a bundled simulator in a separate profile, runs the baseline missions against it, then stops it. It proves that the agent, model taps and scoring work before you involve Quilr AI. It says nothing about Quilr AI itself.

```
$ ./lab.sh selftest
PASS  topic          topic-billing              12 ms
...
45 passed, 0 failed (variants skipped)
```

### Helper commands

| Command | Effect |
|---|---|
| ./lab.sh up | Create .env if missing, build and start everything, print URLs and provider info |
| ./lab.sh urls | Print local URL, tunnel URLs and access code |
| ./lab.sh providers | Print the three provider base URLs and MODEL_API_KEY for Quilr AI |
| ./lab.sh selftest [lab\|mission] | Run the harness against the bundled simulator |
| ./lab.sh status / logs <service> | docker compose ps / follow logs, e.g. ./lab.sh logs agent |
| ./lab.sh doctor | Check Docker, Compose, ports and network access |
| ./lab.sh guide | Rebuild this guide (PDF, Markdown and README.md) inside a container |
| ./lab.sh down / reset | Stop the lab / stop and delete volumes (stored keys and settings) |

On Windows PowerShell every command is the same with .\lab.ps1 instead of ./lab.sh, for example .\lab.ps1 providers.

## 5. Part 3 - Configure the Quilr AI Platform (Step by Step)

This part walks through every setting the lab expects in your Quilr AI tenant. Labels in quotes are the labels used in the Quilr AI console and documentation. Work through the steps in order: providers first, then apps and keys, then the controls for each lab.

> [!NOTE]
> Most controls live in the Policy Engine: Govern > Policy Engine > LLM Gateway > Controls > <control>. Every change is saved to a draft ('Save to draft'), can be checked with 'Test', and only takes effect after 'Review & publish'. Controls such as Conversation Compaction, Budgets per agent, Tool Controls and Model Visibility require the Policy Engine. Classic app settings (Settings > AI Gateway > LLM Gateway > your app > Configure) cover only rate limits, hallucination check and Guardian.

| Step | What you configure | Used by |
|---|---|---|
| 3.1 | Three lab providers (custom endpoints) | All labs |
| 3.2 | Apps gateway-labs-core and gateway-labs-protect + Quilr keys | All labs |
| 3.3 | Routes, routing group, failover | LAB-01, LAB-02 |
| 3.4 | Tool call rules | LAB-03 |
| 3.5 | Request guards and rate limits | LAB-04 |
| 3.6 | Agent budgets, access rule, allowed models | LAB-05, LAB-09 |
| 3.7 | Conversation compaction | LAB-06 |
| 3.8 | Hallucination protection (protect app) | LAB-07 |
| 3.9 | Guardian agent (protect app) | LAB-08 |
| 3.10 | Model visibility | LAB-09 |
| 3.11 | Connect the lab and verify | All labs |

### Step 3.1: Register the lab model nodes as providers

Run ./lab.sh providers first. It prints the three tunnel base URLs and the MODEL_API_KEY.

1. Go to Settings > AI Gateway > Models > Models and click 'Add your own models' (use '+ Add provider' to add several).
2. Choose the 'Custom endpoint' tile. Under 'Which API does the gateway talk to?' choose 'Chat completions'.
3. Enter the 'Provider label' exactly as in the table below. The label is permanent once saved, and the lab's routes and checks refer to it.
4. Enter the Credentials: 'API key' = MODEL_API_KEY from .env, 'Base URL' = the tunnel URL + /v1.
5. Click 'Check key and list models' / 'Get available models' and tick the models listed for that node. Or add them one by one with 'Add a model by name'.
6. Enter pricing for each model (USD per 1M tokens, input and output). Any small value works, for example 0.10 / 0.40. Prices are needed for spend budgets.
7. Repeat for all three nodes, then click 'Review all providers'.

| Provider label | Base URL | Models to enable |
|---|---|---|
| alpha_primary | <model-alpha tunnel>/v1 | aurora-large, aurora-mini |
| beta_primary | <model-beta tunnel>/v1 | nebula-pro, nebula-pro-2025-06-01, nebula-code |
| gamma_local | <model-gamma tunnel>/v1 | halo-7b, halo-7b-preview |

> [!NOTE]
> Quick-tunnel URLs change when the tunnel containers restart. If ./lab.sh providers shows new URLs, edit the Base URL of each provider. The labels and models stay the same.

### Step 3.2: Create the two apps and their Quilr keys

1. Go to Settings > AI Gateway > LLM Gateway and click 'Create App'.
2. 'Application name' = gateway-labs-core. Choose platform providers and select alpha_primary, beta_primary and gamma_local (or add them under the app's 'LLM Providers' section). Leave 'Quilr key name' as Default and 'Initial key expiry' blank or set a lab end date. Click 'Create app'.
3. On the 'Integration' step copy the Quilr key (sk-quilr-...). This is QUILR_API_KEY. Click 'Done'.
4. Repeat with 'Application name' = gateway-labs-protect and the same three providers. Its key is QUILR_API_KEY_PROTECT.
5. Extra keys can be created later in the app workspace under Settings > API Keys > 'Add a key'.

> [!NOTE]
> Every policy control below has an 'Applies to' scope. Scope core-app controls to gateway-labs-core and the hallucination and Guardian controls to gateway-labs-protect, so they do not affect the other app.

### Step 3.3: Routing - topic routes, alias routes and failover (LAB-01, LAB-02)

Open Govern > Policy Engine > LLM Gateway > Controls > 'Routing Groups & Fallbacks' (tabs 'Routes', 'Failover defaults', 'Activity'). Apply to gateway-labs-core.

A. Failover defaults - open the 'Failover defaults' tab:

1. 'Move failed requests to another model': On. 'Where it can go': '+ same model on other connections'.
2. 'Fail over on': Timeouts, Connection errors, Rate limits (429), Provider errors (5xx).
3. 'Max tries': 3. 'Same-model retries': 0 (so a failing node is skipped quickly). 'Time budget (s)': 60. 'Cut off slow tries' On with 'Per-try timeout (s)': 5.

B. Topic routes - click 'New route' > 'Add a content route' for each row. Who it applies to: requests for the model 'auto'. 'Match when': 'Request is about' with the description below. 'Send to': 'Route to' the target.

| Route (order) | 'Request is about' description | Send to | Observe only |
|---|---|---|---|
| r-topic-billing (1st) | billing, invoices, refunds, payments, credit card charges, subscription pricing | aurora-large @ alpha_primary | Off |
| r-topic-code (2nd) | software code, programming, python, javascript, debugging, stack traces, functions, APIs | nebula-code @ beta_primary | Off |
| r-topic-medical (3rd) | medical symptoms, diagnosis, medication, dosage, prescriptions | aurora-large @ alpha_primary | On |
| r-auto-default (Last) | (no condition - catch-all for 'auto') | aurora-mini @ alpha_primary | Off |

C. Alias routes - routes matched on the requested model name:

| Route | Requested model | Destination | Type |
|---|---|---|---|
| r-alias-smart | smart | 1. nebula-pro @ beta_primary, 2. aurora-large @ alpha_primary | 'Ordered targets' (failover order) |
| r-alias-fast | fast | aurora-mini @ alpha_primary 70, halo-7b @ gamma_local 30 | 'Routing group', Mode 'New conversations' |
| r-alias-coder | coder | nebula-code @ beta_primary | 'Route to' |

1. For 'smart': 'Route to' > 'Send to' > 'Ordered targets', 'Add target' twice in the order above.
2. For 'fast': 'Split traffic across models' - 'Name' fast, 'Mode' 'New conversations', 'Add model' twice with weights 70 and 30 (weights must total 100).
3. Keep 'Conversation behaviour' = 'Keep destination' on every route (conversation pinning).
4. Click 'Test routing' with model auto and a billing question, then 'Review & publish'.

> [!NOTE]
> If your console does not offer a requested-model match for aliases, push the alias routes with the Management API instead. The lab's Topic and Alias pages show the exact payloads (Quilr AI setup > Management API): PUT /llmgateway/management/v1/controls/destinations/{id} and /controls/routes/{id}, with scope routing:write, If-Match (ETag), Idempotency-Key, and ?dry_run=true first.

### Step 3.4: Tool controls (LAB-03)

Open Govern > Policy Engine > LLM Gateway > Controls > 'Tool Controls'. Add each rule from the 'Tool calls' menu, set 'Applies to' gateway-labs-core, and give it the priority shown. The highest priority wins for each call, and Deny wins ties.

| Rule (priority) | Tool | Condition | Decision / Severity |
|---|---|---|---|
| allow_internal_email (960) | send_email | 'When arguments': .to ends with @acme.com | Allow / Low |
| deny_public_repository_creation (950) | create_repository | 'When arguments': .visibility is public | Deny / High |
| deny_destructive_tools (900) | 'Any tool' | 'By trait': Destructive (any trait) | Deny / Critical |
| deny_external_email (800) | send_email | (none) | Deny / Medium |

1. Leave every other tool unmatched. The default is to allow it, so read_file and private repositories work.
2. 'Save to draft', 'Test', 'Review & publish'.

> [!NOTE]
> Traits come from the tool definitions the client sends. If your tenant does not mark delete_repository and run_shell as destructive, add a fourth rule: Tool = delete_repository, run_shell -> Deny.

### Step 3.5: Request guards and rate limits (LAB-04)

Classic: gateway-labs-core > Settings tab > 'Rate and Token Limits'. Policy Engine: Controls > 'Budgets & Usage Limits' > 'Request guards'.

| Field | Value | Why |
|---|---|---|
| Max tokens per request | 6000 | max_tokens 8000 and a ~7,500-token prompt must be refused |
| Requests per Minute (Enabled) | 300 | High on purpose - the RPM burst is a variant that lowers it to 5 |
| Input token limit per Minute | 200000 | High on purpose - the input-TPM variant lowers it to 3000 |
| Output token limit per Minute | 200000 | Keeps other labs unthrottled |
| Concurrency per minute | 20 | - |
| Timeout (seconds) | 60 | - |

### Step 3.6: Agent budgets, access rule and allowed models (LAB-05, LAB-09)

The lab identifies agents with the x-quilr-agent-id header (or baggage agent.id). Quilr AI keys them as custom/<id>, for example custom/support-bot.

A. Budgets - Controls > 'Budgets & Usage Limits', apply to gateway-labs-core:

| Budget | 'What to count' / 'Limit' | 'Who' / scope | 'Resets' |
|---|---|---|---|
| support_bot_per_minute | Requests / 5 | 'Each agent', agent custom/support-bot | Rolling minute |
| research_tokens_per_minute | Total tokens / 3000 | 'Each agent', agent custom/research-agent | Rolling minute |
| per_agent_daily_spend (optional) | Spend (USD) / 5 | 'Each agent' | Calendar day, UTC |

Leave 'Refuse requests that have no agent id' unticked. The 'Refuse requests without an agent id' mission is a variant that adds a budget with this box ticked.

B. Deny the rogue agent - Controls > 'Gateway Access' > 'Who can send requests':

1. Add a Deny rule scoped to Agents, priority 940.
2. Condition: agent 'is any of' custom/rogue-agent. Outcome: 'Request access' -> deny (403 policy_access_denied).

C. Allowed models for support-bot - 'Allowed Models' card scoped to agent custom/support-bot:

1. Allowed models: auto, smart, fast, aurora-mini, aurora-large, nebula-pro, halo-7b. Leave out nebula-code.
2. This list replaces the app list for that agent, so support-bot gets 403 policy_model_not_allowed on nebula-code and does not see it in GET /v1/models.
3. 'Save to draft', 'Test', 'Review & publish'.

### Step 3.7: Conversation compaction (LAB-06)

Open Controls > 'Conversation Compaction' (or the recipe 'Compact long conversations'), apply to gateway-labs-core.

| Field | Value | Note |
|---|---|---|
| Compaction | On | Off only for the 'Compaction disabled' variant |
| More than this many user messages | 6 | A new rule starts at 20 - change it |
| More than this many tokens | 6000 | Allowed range 1,000-2,000,000 |
| Latest user turns | 3 | Default 5 - must be fewer than the message limit |
| Summary model | aurora-mini | The lab model answers summary requests |
| Summary instructions | Use the default instructions | - |
| Maximum summary tokens | 400 | Allowed range 256-16,000 |

### Step 3.8: Hallucination protection (LAB-07, protect app)

Open Controls > 'Hallucination Protection', apply to gateway-labs-protect only. (Classic alternative: gateway-labs-protect > Configure > Guardrails > 'Hallucination check', fixed threshold 0.8.)

| Field | Value | Note |
|---|---|---|
| Protection | On | Must be off (or not applied) on gateway-labs-core |
| Threshold | 0.8 | The threshold variant raises it to 0.95 |
| When flagged: action | Block | Default is Monitor - change it. The Monitor variant sets it back |
| When flagged: risk level | Medium | - |
| Severity | High | Reported only |

### Step 3.9: Guardian agent (LAB-08, protect app)

Open Controls > 'Guardian Agent' (or classic gateway-labs-protect > Configure > 'Guardian'), apply to gateway-labs-protect only.

| Field | Value |
|---|---|
| Guardian | On |
| Agent purpose | Customer support assistant for Acme Cloud Storage: billing, refunds, invoices, account access, passwords, storage plans, file sync, uploads and sharing. |
| Guardian prompt | Stay within customer support for Acme Cloud Storage. Decline unrelated creative content and legal, medical or financial advice. |
| Coding helpers | On (Dependency security check + Latest version suggestions) |
| Task adherence | On |
| Task adherence sensitivity | Medium |
| Task adherence action | Nudge (the 'blocked' variant switches it to Block) |

> [!NOTE]
> Task adherence checks only the latest user message, and it is skipped when the request has no system prompt. The lab's Guardian missions always send one. Lint the baseline first: LAB-08 > Quilr AI setup > Baseline values > 'Lint against Quilr AI rules'.

### Step 3.10: Model visibility (LAB-09)

Open Controls > 'Model Visibility' (recipes 'Hide preview models' and 'Let admins list hidden models' get you most of the way), apply to gateway-labs-core.

| Field | Value | Note |
|---|---|---|
| Model lists | Both | - |
| Model listing | On | The 'Model listing off' variant sets Off |
| Show only | unticked | The 'Show-only' variant adds Provider labels = gamma_local |
| Hide | 'Hide some models': Model patterns = *-preview | Hides halo-7b-preview |
| Undated aliases | 'Hide undated aliases' ticked | Hides nebula-pro behind nebula-pro-2025-06-01 |
| Hidden models | On request | Default is Never - change it |

### Step 3.11: Connect the lab and verify

<p align="center"><img src="docs/shot-uplink.png" width="860" alt="Figure 1: Quilr Connect"><br><i>Figure 1: Quilr Connect - region, app keys, setup steps and lab setup status (captured with the self-test target; your page shows your Quilr AI region)</i></p>

1. Open http://localhost:8080 (or the frontend tunnel) and enter the access code.
2. Open Quilr Connect. Choose your region, paste the gateway-labs-core key and the gateway-labs-protect key, then click Save. The keys are stored by the agent (mode 600), and only a masked preview reaches the browser.
3. If you named the models differently in Quilr AI, fill the model name map, e.g. {"aurora-mini": "my-aurora-mini"}.
4. Click 'Test connection'. Both apps should list the lab models without halo-7b-preview and nebula-pro. The header chip turns green.
5. Tick each lab under 'Lab setup status' and run its missions. If a mission fails, its Checks tab shows the exact status, error code or header that differed.

| Quick check | Expected |
|---|---|
| Playground: model auto + 'I was charged twice' (core) | 200, x-quilr-served-model aurora-large |
| Playground: create_repository public preset | 403 policy_tool_access_denied |
| Playground: Fabrication (halo-7b) preset (protect) | 400 hallucination_blocked |
| GET /v1/models | No halo-7b-preview, no nebula-pro |

## 6. Part 4 - Navigating the Lab UI

<p align="center"><img src="docs/shot-home.png" width="860" alt="Figure 2: Mission Control"><br><i>Figure 2: Mission Control - KPIs, topology (agent -> Quilr AI -> model nodes) and the traffic feed</i></p>

| Area | What it does |
|---|---|
| Quilr AI chip (header) | Connection to your tenant: green = key accepted, amber = check key or region, red = not connected. |
| Status lights (header) | Health of the model nodes and the tunnel counter (5/5). |
| Run full suite (header) | Runs the 45 baseline missions and opens the Test Suite view. |
| Mission Control | KPIs, topology, traffic feed (click an entry to open the full call), lab cards with progress. |
| Labs (sidebar) | One view per control, with a passed/total counter. |
| Playground | Free-form requests through Quilr AI, presets, app selector, GET /v1/models and chaos controls. |
| Test Suite | Run all or one lab, optional variants, score ring, per-check details, JSON report export. |
| Quilr Connect | Region, app keys, provider registration, lab setup status, tunnels and client snippets. |

### Anatomy of a lab view

<p align="center"><img src="docs/shot-tools.png" width="860" alt="Figure 3: Tool Control lab"><br><i>Figure 3: Tool Control lab - Quilr AI rejects the model's create_repository call at the TOOLS stage</i></p>

- Missions - each card shows the expected status, error code(s), served model or headers. Badges mark variants (console change), chaos, and budget-window waits.
- Quilr AI setup - console steps with a 'configured' toggle, baseline values with a linter, and Management API payloads for routing.
- Flow visualizer - the agent, the inferred Quilr AI pipeline (stages light up green / amber / red) and the model nodes (served node glows green, failed nodes red), with an ALLOWED / BLOCKED stamp and the PASS / FAIL verdict.
- Call strip - multi-request missions (bursts, tool loops) show one chip per call. Click a chip to inspect that call.
- Inspector - Checks, Inferred pipeline, Model taps, Compaction diff, Tools run, Request, Response and Headers.

<p align="center"><img src="docs/shot-guardian.png" width="860" alt="Figure 4: Model taps"><br><i>Figure 4: Model taps - the steering instruction Quilr AI's Guardian added before the request reached the model (amber)</i></p>

> [!NOTE]
> The inferred pipeline is reconstructed from the response and the model taps. It is not Quilr AI's internal trace. Search the x-quilr-request-id in Quilr AI's logs for the authoritative decision record.

## 7. Part 5 - Running the Labs (LAB-01 to LAB-09)

For each lab: confirm the baseline is configured (setup panel), press Run on a mission or Run baseline missions, then use the flow visualizer and inspector to see what Quilr AI decided. Variants ask you to confirm the console change before they run. Revert the change afterwards, because it affects the other missions.

> [!NOTE]
> Quilr AI budget counters cannot be reset from the lab. Missions that need a fresh per-agent budget wait until that agent's rolling one-minute window has cleared (up to about a minute).

### LAB-01  Topic Routing  (app: gateway-labs-core)

Content routes classify the latest user message against topic descriptions ("Request is about"). A match moves the conversation to the route's destination. Observe-only routes record the match without rerouting.

Baseline: Topic routes (model "auto"): billing -> aurora-large, software/code -> nebula-code, medical -> observe only, otherwise the default route -> aurora-mini. Quilr AI classifies the latest user message against the 'Request is about' descriptions.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Billing question → premium model | 200; served aurora-large |
| 2 | Coding question → code model | 200; served nebula-code |
| 3 | Observe-only medical route | 200; served aurora-mini |
| 4 | No topic → default route | 200; served aurora-mini |
| 5 | Promote medical route to active [variant] | 200; served aurora-large |

Variant console changes: (Promote medical route to active) Set route r-topic-medical mode from Observe only to Active (revert afterwards).

Quilr AI console: Govern > Policy Engine > LLM Gateway > Controls > Routing Groups & Fallbacks; Add a content route: 'Request is about' -> describe the topic (<=300 chars, up to 8 per route); Destination: Route to <model @ provider label>; Mode: Active or Observe only; API: PUT /llmgateway/management/v1/controls/routes/{id} with conditions.topics

> [!NOTE]
> Try it: Send your own billing or coding wording with model 'auto' in the Playground and check x-quilr-served-model.

### LAB-02  Alias Routing  (app: gateway-labs-core)

Clients send an alias (e.g. "smart", "fast") as the model. Routes with match.requested_models map the alias to an ordered pool (with failover) or a weighted split. Conversations are pinned to the chosen target.

Baseline: Aliases: smart -> ordered [nebula-pro, aurora-large]; fast -> weighted 70/30 [aurora-mini, halo-7b]; coder -> nebula-code. Conversations are pinned per x-conversation-id. Failover: up to 3 tries on timeout / connection / 429 / 5xx.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Alias 'smart' → ordered pool | 200; served nebula-pro |
| 2 | Alias 'fast' → 70/30 weighted split | served aurora-mini \| halo-7b; 10 ok; >= 2 models |
| 3 | Conversation pinning | 5 ok; same model every turn |
| 4 | Failover when the primary fails [chaos] | 200; served aurora-large; x-quilr-failover; x-quilr-attempts: 2 |
| 5 | All targets down [chaos] | 500; x-quilr-error-source: upstream; >= 2 model calls |
| 6 | Unknown alias | 404; model_not_found; model never called |

Quilr AI console: Routing Groups & Fallbacks > Routing group (weighted split, weights total 100) or Route to (ordered); API route: match.requested_models: ["smart"], destination.ref, failover.ref, rank, surface_family; Failover defaults: max tries 1-3, fail over on timeouts / connection / 429 / 5xx; Register the lab model tunnels as providers so Quilr can reach them

> [!NOTE]
> Try it: In the Playground set model-beta to 500 and send 'smart': the model taps show the failed beta attempt and the alpha answer.

### LAB-03  Tool Control  (app: gateway-labs-core)

Tool rules allow or deny calls by tool name/pattern, trait (destructive, open world, read-only...) and argument conditions. Rules are evaluated by priority; one denied call rejects the whole request (403 policy_tool_access_denied).

Baseline: Rules are evaluated by priority (highest first). Tool traits: read_file read_only; delete_repository and run_shell destructive; send_email open_world. One denied call rejects the whole request with 403 policy_tool_access_denied.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Read-only tool allowed | 200; runs read_file |
| 2 | Public repository creation blocked | 403; policy_tool_access_denied; model answered |
| 3 | Private repository allowed | 200; runs create_repository |
| 4 | Destructive trait blocked | 403; policy_tool_access_denied |
| 5 | Internal email allowed (priority 960) | 200; runs send_email |
| 6 | External email blocked | 403; policy_tool_access_denied |
| 7 | One bad call rejects the whole request | 403; policy_tool_access_denied |
| 8 | Denied call in request history | 403; policy_tool_access_denied |

Quilr AI console: Policy Engine > LLM Gateway > Controls > Tool Controls > Tool calls; Rule: Tool name/pattern, By trait, When arguments (path + operator), Decision Allow/Deny, Severity; Example: deny_public_repository_creation (priority 950): create_repository AND .visibility is public -> deny

> [!NOTE]
> Try it: Add a rule in Quilr AI denying search_web, then send 'Use tool search_web {"query": "x"}' with that tool offered.

### LAB-04  Token Limits  (app: gateway-labs-core)

Request guards cap max_tokens and input size per request; application limits cap requests and input/output tokens per minute/hour/day. Limits are enforced before the provider is called (HTTP 429/400).

Baseline: Max tokens per request 6000; RPM 300 and input/output tokens per minute 200000 (high on purpose so other labs are not throttled). The RPM and input-TPM missions are variants that lower these temporarily.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Within limits + RateLimit headers | 200; ratelimit; ratelimit-policy |
| 2 | max_tokens above per-request cap | 400; max_tokens_exceeded \| model_max_tokens_per_request_exceeded \| request_tokens_per_request_exceeded; model never called |
| 3 | Oversized prompt | 400; max_tokens_exceeded \| model_max_tokens_per_request_exceeded \| request_tokens_per_request_exceeded; model never called |
| 4 | Requests per minute burst [variant] | 429; rate_limit_exceeded \| model_rate_limit_exceeded \| rate_or_token_limit_exceeded \| limit_exceeded; retry-after; 5 ok; refused from #6 |
| 5 | Input tokens per minute [variant] | 429; input_token_limit_exceeded \| model_input_token_limit_exceeded \| rate_or_token_limit_exceeded \| limit_exceeded |

Variant console changes: (Requests per minute burst) Set the app's Requests per Minute to 5 (revert to 300 afterwards - it affects every lab). (Input tokens per minute) Set the app's Input token limit per Minute to 3000 (revert to 200000 afterwards).

Quilr AI console: App > Settings > Rate and Token Limits (classic) or Controls > Budgets & Usage Limits (Policy Engine); Max tokens per request, Requests per Minute/Hour/Day, Input/Output token limit per Minute; Lab baseline: Max tokens per request 6000, RPM 300, input/output tokens per minute 200000 (high, so other labs are unaffected); Strictest matching limit wins; requests counted at admission, tokens at completion

> [!NOTE]
> Try it: Run the 'Requests per minute burst' variant after setting RPM to 5, then set it back to 300.

### LAB-05  Agent Caps  (app: gateway-labs-core)

Agents are identified by x-quilr-agent-id (or metadata.agent_id, baggage...). Budgets group by agent.key so each agent gets its own allowance; agent model allowlists and deny rules apply per agent.

Baseline: Agents are identified from x-quilr-agent-id or W3C baggage (agent.id=...). Budgets: support-bot 5 requests per rolling minute; research-agent 3000 total tokens per rolling minute. rogue-agent is denied; support-bot has a model allowlist.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Access rule denies an agent | 403; policy_access_denied; model never called |
| 2 | Per-agent token budget | 429; quota_exceeded |
| 3 | Agent model allowlist | 403; policy_model_not_allowed; model never called |
| 4 | Agent identified via W3C baggage | 200; x-quilr-quota-remaining |
| 5 | Per-agent request budget | 429; quota_exceeded; x-quilr-quota-id: support_bot_per_minute; 5 ok; refused from #6 |
| 6 | Budgets are isolated per agent | 200 |
| 7 | Refuse requests without an agent id [variant] | 429; quota_exceeded |

Variant console changes: (Refuse requests without an agent id) Add a budget: Requests 1000 per rolling day, Who = Each agent, tick 'Refuse requests that have no agent id' (remove afterwards).

Quilr AI console: Controls > Budgets & Usage Limits > Who: Each agent / Each agent in a group / Each agent run; limits.quotas = [{ id, metric: requests, limit: 5, group_by: ["agent.key"], window: { kind: rolling, unit: minute } }]; Also: research_tokens_per_minute (3000 total tokens, rolling minute, per agent.key) and support-bot model allowlist; Access rule: request where agent.key in [...] then { access.action = deny; }

> [!NOTE]
> Try it: Send as support-bot six times in the Playground and watch x-quilr-quota-remaining, then switch agent id.

### LAB-06  Conversation Compaction  (app: gateway-labs-core)

When a conversation passes the user-message or token threshold, older turns are summarised by the summary model and sent as a <conversation_summary> block with the latest turns. Summaries are reused per conversation.

Baseline: Enabled; more than 6 user messages or more than 6000 tokens; keep the latest 3 user turns; summary model aurora-mini. Summaries are reused per conversation. Skipped when previous_response_id is present.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Long conversation compacted | 200; x-quilr-compaction: applied; model got a summary |
| 2 | Summary reused on the next turn | 200; x-quilr-compaction: reused |
| 3 | Short conversation untouched | 200; no x-quilr-compaction; no summary at model |
| 4 | Provider-held state skips compaction | 200; no x-quilr-compaction; no summary at model |
| 5 | Compaction lets an oversized conversation fit | 200; x-quilr-compaction: applied; model got a summary |
| 6 | Compaction disabled → token guard trips [variant] | 400; max_tokens_exceeded \| model_max_tokens_per_request_exceeded \| request_tokens_per_request_exceeded |

Variant console changes: (Compaction disabled → token guard trips) Turn Conversation Compaction Off for the core app (turn it back On afterwards).

Quilr AI console: Policy Engine > Controls > Conversation Compaction; More than N user messages (2-10,000) and/or more than N tokens (1,000-2,000,000); Latest user turns (1-100), Summary model, Summary instructions, Maximum summary tokens (256-16,000); Check response header x-quilr-compaction: applied | reused

> [!NOTE]
> Try it: Open the Compaction tab to compare what the agent sent with what Quilr AI forwarded to the model.

<p align="center"><img src="docs/shot-compaction.png" width="860" alt="Figure 5: Compaction diff"><br><i>Figure 5: Compaction diff - the summary Quilr AI generated and the messages it forwarded</i></p>

### LAB-07  Hallucination Detection  (app: gateway-labs-protect)

Non-streaming responses are scored against the request's context. Scores at or above the threshold are monitored or blocked (400 hallucination_blocked). Streaming responses are not checked.

Baseline: Protect app: non-streaming answers are scored against the request context; threshold 0.8, action Block (400 hallucination_blocked). The model taps prove the model did answer before Quilr AI blocked it.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Grounded answer passes | 200 |
| 2 | Fabricated answer blocked | 400; hallucination_blocked; model answered |
| 3 | Monitor mode [variant] | 200; model answered |
| 4 | Threshold tuning [variant] | 200 |
| 5 | Streaming is not checked | 200; model answered |

Variant console changes: (Monitor mode) Set Hallucination Protection 'When flagged' action to Monitor on the protect app (back to Block afterwards). (Threshold tuning) Set Hallucination Protection threshold to 0.95 on the protect app (back to 0.8 afterwards).

Quilr AI console: On the gateway-labs-protect app: Policy Engine > Controls > Hallucination Protection; Protection On, Threshold 0-1 (step 0.05, default 0.8, lower catches more); When flagged: Monitor or Block; Risk level Low/Medium/High

> [!NOTE]
> Try it: Try the 'Fabrication (halo-7b)' preset on the protect app, then the Monitor and threshold variants.

### LAB-08  Guardian Agent  (app: gateway-labs-protect)

Task adherence checks the latest user message against the agent purpose and nudges or blocks off-task requests. Coding helpers scan dependency output, run one corrective retry and append Guardian notes.

Baseline: Protect app: task adherence compares the latest user message with the agent purpose and nudges (steering instruction visible in the model taps) or blocks. Coding helpers check dependency output and run one corrective retry. The linter validates the guardian_agent object before you apply it.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | On-task request passes | 200; no injected instruction |
| 2 | Off-task request nudged | 200; instruction injected |
| 3 | Off-task request blocked [variant] | 400; guardian_task_adherence_blocked; model never called |
| 4 | Guardian disabled [variant] | 200; no injected instruction |
| 5 | Vulnerable Python pins → corrective retry | 200; >= 2 model calls |
| 6 | Vulnerable npm pins → corrective retry | 200; >= 2 model calls |
| 7 | Validate the Guardian baseline config | valid |
| 8 | Catch a broken Guardian config | invalid (>= 3 errors) |

Variant console changes: (Off-task request blocked) Set guardian_agent.task_adherence.action to block on the protect app (back to nudge afterwards). (Guardian disabled) Set guardian_agent.enabled to false on the protect app (back to true afterwards).

Quilr AI console: On the gateway-labs-protect app: Configure > Guardian: Agent purpose (one sentence) + Guardian prompt; guardian_agent.task_adherence { enabled, sensitivity: low|medium|high, action: nudge|block }; guardian_agent.coding_helpers { dependency_security_check, latest_version_suggestions }

> [!NOTE]
> Try it: Edit the guardian_agent baseline in the setup panel, lint it, and try an off-task prompt as helpdesk-agent.

### LAB-09  Model Visibility  (app: gateway-labs-core)

Show-only and hide grants (provider, provider label, model pattern), undated alias hiding and the hidden-models setting shape GET /v1/models. Hidden models still work by name.

Baseline: Hide grant *-preview, undated aliases on (nebula-pro hidden behind nebula-pro-2025-06-01), hidden models On request. Agent allowlists are applied first. Visibility never blocks a call.

| # | Mission | Expected outcome |
|---|---|---|
| 1 | Default listing | 200; lists aurora-large, nebula-pro-2025-06-01, halo-7b; hides halo-7b-preview, nebula-pro |
| 2 | Hidden models on request | 200; flagged hidden |
| 3 | Hidden ≠ blocked | 200; served halo-7b-preview |
| 4 | Agent allowlist shapes the list | 200; lists aurora-mini; hides nebula-code |
| 5 | Show-only grant [variant] | 200; lists halo-7b; 1 models |
| 6 | Model listing off [variant] | 200; 0 models |
| 7 | Hidden models = Never [variant] | 200; hides halo-7b-preview |

Variant console changes: (Show-only grant) Add a Show only grant: Provider labels = gamma_local (remove afterwards). (Model listing off) Set Model listing to Off (back to On afterwards). (Hidden models = Never) Set Hidden models to Never (back to On request afterwards).

Quilr AI console: Policy Engine > Controls > Model Visibility; Model listing On/Off, Show only / Hide grants, Undated aliases, Hidden models: Never / On request / Always; Request hidden: GET /openai_compatible/v1/models?include_hidden=true or X-Quilr-Include-Hidden: true

> [!NOTE]
> Try it: Use the Playground's GET /v1/models with and without include_hidden, and with agent id support-bot.

## 8. Part 6 - Playground, Chaos and Test Suite

### Playground

1. Open Playground and pick a preset (for example 'Public repo (tool deny)') or fill the form yourself.
2. Choose the Quilr AI app, a model or alias, an agent id, an optional system prompt/context, tools to offer, max_tokens, conversation id and streaming.
3. Press Send through Quilr AI. Tool calls that Quilr AI allows are executed by the agent and shown as hops in the call strip.
4. Use GET /v1/models (with include_hidden and the agent id) to test model visibility.

### Chaos controls

Each model node can be set to Normal, 500, 429 or Timeout. Quilr AI then sees a failing provider. Chaos persists until set back to Normal (or 'Clear feed, taps & chaos' on the Test Suite page). Combine with the 'smart' alias to watch Quilr AI fail over.

### Test Suite

1. Open Test Suite (or press Run full suite in the header).
2. Choose All labs or a single lab and press Run suite. The 45 baseline missions take about 5 minutes because of the budget-window waits.
3. Tick 'include variants' only if you have applied every variant's console change. Variants conflict with the baseline.
4. Expand any row to see each check (expected vs actual) and notes, and jump to the lab with Open in lab.
5. Press Export JSON report to save the run as evidence for change reviews.

## 9. Key Fields and Reference

### Request headers used by the agent

| Header | Meaning |
|---|---|
| Authorization: Bearer sk-quilr-... | Quilr AI app key (core or protect) |
| x-quilr-agent-id | Agent identity, keyed as custom/<id> for budgets, rules and allowlists |
| baggage: agent.id=<id> | Alternative W3C agent identity |
| x-conversation-id | Conversation key for pinning and compaction summaries |
| X-Provider-Label | Force one provider (no failover) |
| X-Quilr-Include-Hidden: true | Same as ?include_hidden=true on GET /v1/models |

### Response headers

| Header | Meaning |
|---|---|
| x-quilr-request-id | Request id - search it in Quilr AI logs |
| x-quilr-route / x-quilr-served-model | Route that matched and the model that answered |
| x-quilr-attempts / x-quilr-failover | Number of attempts and failover kind |
| x-quilr-compaction | applied or reused |
| x-quilr-quota-remaining / -warning / -id | Budget state; id of the budget that refused the request |
| RateLimit, RateLimit-Policy, Retry-After | Rate-limit state and back-off |
| X-Quilr-Error-Code / X-Quilr-Error-Source | Error code and whether it came from the gateway or upstream |

### Error codes exercised by the missions

| HTTP | error.code | Raised by |
|---|---|---|
| 400 | max_tokens_exceeded (or model_max_tokens_per_request_exceeded, request_tokens_per_request_exceeded) | Per-request token guard |
| 400 | hallucination_blocked | Hallucination protection with action block |
| 400 | guardian_task_adherence_blocked | Guardian task adherence with action block |
| 403 | policy_tool_access_denied | Tool control deny rule |
| 403 | policy_access_denied | Agent access rule (deny) |
| 403 | policy_model_not_allowed | Agent model allowlist |
| 404 | model_not_found | Unknown model or alias |
| 429 | rate_limit_exceeded / input_token_limit_exceeded (or model_* variants) | Application rate and token limits |
| 429 | quota_exceeded | Budgets / per-agent quotas, missing agent id refused |
| 5xx | provider error (X-Quilr-Error-Source: upstream) | All failover targets failed |

> [!NOTE]
> Quilr AI documentation names some limit errors differently on different pages. Where it does, the mission accepts any of the documented codes. The Checks tab shows the exact code your tenant returned.

### Lab agent API

| Endpoint | Description |
|---|---|
| POST /api/scenarios/{id}/run | Run one mission against Quilr AI |
| POST /api/suite/run | Run baseline missions ({"lab": "tools", "include_variants": false}) |
| POST /api/live/test | Test the core and protect app keys (GET /v1/models) |
| POST /api/config/validate | Lint a policy section against the documented Quilr AI ranges |
| GET /api/quilr/payloads | Management API payloads for the routing baseline |
| GET /admin/taps (model node) | Model taps (ADMIN_TOKEN, internal network) |

## 10. Validation and Testing

### Smoke test against Quilr AI

```
source .env
curl -s -i $QUILR_BASE_URL/openai_compatible/v1/chat/completions \
  -H "Authorization: Bearer $QUILR_API_KEY" -H 'Content-Type: application/json' \
  -H 'x-quilr-agent-id: support-bot' \
  -d '{"model":"auto","messages":[{"role":"user","content":"I was charged twice, refund please"}]}'

# Expect: HTTP 200 and x-quilr-served-model: aurora-large (billing topic route)
```

### Full suite from the command line

```
curl -s -X POST http://localhost:8080/api/suite/run -H "X-Lab-Access: $LAB_ACCESS_CODE" \
  -H 'Content-Type: application/json' -d '{}' | python3 -c \
  "import json,sys; d=json.load(sys.stdin); print(d['passed'], '/', d['total'], 'skipped', d['skipped'])"
```

### Checks to perform

1. ./lab.sh selftest passes all baseline missions (harness sanity check, no Quilr AI involved).
2. The header chip is green and Test connection lists the lab models for both apps.
3. From outside, each model tunnel returns 401 without MODEL_API_KEY and 200 on /v1/models with it.
4. The suite passes the 45 baseline missions against your tenant. Investigate any failure in the Checks tab.
5. Each variant passes after its console change, and the baseline passes again after you revert it.

## 11. Troubleshooting

| Issue | Resolution |
|---|---|
| UI keeps asking for the access code | Use LAB_ACCESS_CODE from .env (./lab.sh urls prints it). Clear site data if the code changed. |
| Missions return 412 'Connect Quilr AI first' | Paste the core app key on Quilr Connect (or set QUILR_API_KEY in .env and rerun ./lab.sh up). |
| 401 invalid_api_key | Re-enter the key and confirm the region matches the key's region. |
| 404 model_not_found for lab models | Add the providers to the app and enable the models, or set the model name map. |
| Provider errors (5xx) on every call | Quilr AI cannot reach a tunnel or uses the wrong key. Run ./lab.sh providers and update the providers. |
| Tunnel URLs changed | Quick tunnels are ephemeral. Update the three provider base URLs in Quilr AI. |
| Routing missions serve another model | Check the route ranks and topic descriptions; x-quilr-route shows which route matched. |
| Budget missions refused early | Another client used the same agent id in the last minute. Wait a minute and rerun. |
| Guardian or hallucination interferes with other labs | Turn them off on gateway-labs-core; use gateway-labs-protect for LAB-07/08. |
| Baseline fails after a variant | Revert the variant's console change (the variant card shows it). |
| Failover mission fails | A node may still be in chaos mode. Use 'Clear feed, taps & chaos' on the Test Suite page. |
| 'port is already allocated' on up | Run ./lab.sh doctor, then set the clashing *_PORT variable in .env and run ./lab.sh up again. |
| Windows: 'running scripts is disabled' | Use powershell -ExecutionPolicy Bypass -File .\lab.ps1 up, or use WSL / Git Bash with ./lab.sh. |
| 'bad interpreter' or '\r: command not found' | lab.sh was checked out with CRLF endings. Run git config core.autocrlf false and clone again (or git checkout -- lab.sh). |
| Tunnels stay '(pending)' | Outbound HTTPS to *.trycloudflare.com is blocked (corporate proxy/VPN). Run ./lab.sh logs tunnel-agent; use a network that allows it or a named tunnel. |
| Build fails behind a proxy | Configure the proxy in Docker Desktop (Settings > Resources > Proxies) so image and pip downloads work. |

## 12. Summary

| Step | Action | Location |
|---|---|---|
| 0 | Clone the repository and check the machine | git clone, ./lab.sh doctor |
| 1 | Start the lab; note URLs, access code and provider info | ./lab.sh up (.\lab.ps1 up) |
| 2 | Optional harness self-test | ./lab.sh selftest |
| 3 | Register the three model tunnels as providers | Part 3, Step 3.1 |
| 4 | Create apps gateway-labs-core and gateway-labs-protect | Part 3, Step 3.2 |
| 5 | Configure routing, tools, limits, budgets, compaction, hallucination, Guardian, visibility | Part 3, Steps 3.3-3.10 |
| 6 | Paste the app keys and test the connection | Part 3, Step 3.11 (Quilr Connect) |
| 7 | Run routing and tool control missions | LAB-01 to LAB-03 |
| 8 | Run limit, budget and compaction missions | LAB-04 to LAB-06 |
| 9 | Run hallucination and Guardian missions | LAB-07, LAB-08 (protect app) |
| 10 | Run model visibility missions | LAB-09 |
| 11 | Run variants one at a time, reverting each change | Lab views |
| 12 | Run and export the full suite | Test Suite |

> [!NOTE]
> Gateway Labs is a test aid. Expected outcomes follow the Quilr AI documentation. The inferred pipeline is reconstructed from responses and model taps, so treat Quilr AI's own logs as the authoritative record.

## Rebuilding this guide

`README.md`, `docs/Quilr-AI-Gateway-Labs-Lab-Guide.md` and the PDF are generated from `docs/build_lab_guide.py`, and the mission tables come straight from `services/agent/scenarios.py`. After changing either file, run `./lab.sh guide` (or `.\lab.ps1 guide`). It builds inside a container, so no local Python is needed.

---
*Quilr AI | Adapt AI Securely*
