"""
Builds the Gateway Labs lab guide as Markdown + Quilr AI branded PDF.
Mission tables are generated from services/agent/scenarios.py so the guide
always matches what the lab actually runs.

Run:  python3 docs/build_lab_guide.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "services", "agent"))

import generate_pdf_template as T  # noqa: E402
from scenarios import LABS, SCENARIOS  # noqa: E402

T.DOCUMENT_TITLE = "Gateway Labs - Lab Guide"
T.DOCUMENT_SUBTITLE = "Testing Your Quilr AI LLM Gateway Controls"
T.VERSION = "2026.12.07"
REPO_URL = os.environ.get("LAB_REPO_URL", "https://github.com/<your-account>/gateway-labs")
T.OUTPUT_FILENAME = "Quilr-AI-Gateway-Labs-Lab-Guide.pdf"
MD_FILENAME = "Quilr-AI-Gateway-Labs-Lab-Guide.md"

ASCII = {"→": "->", "←": "<-", "≠": "!=", "—": "-", "–": "-", "·": "-", "≥": ">=", "≤": "<=", "…": "...", "’": "'",
         "“": '"', "”": '"', "×": "x", "✓": "OK", "›": ">", "⇄": "<->", "⚠": "!"}


def a(s):
    s = str(s)
    for k, v in ASCII.items():
        s = s.replace(k, v)
    return s.encode("latin-1", "replace").decode("latin-1")


# ------------------------------------------------------------------ content
C = []  # list of ops
h = lambda t: C.append(("h", t))
sub = lambda t: C.append(("sub", t))
p = lambda t: C.append(("p", t))
b = lambda t: C.append(("b", t))
info = lambda t: C.append(("info", t))
code = lambda t: C.append(("code", t))
img = lambda f, cap: C.append(("img", f, cap))


def n(*steps):
    for i, s in enumerate(steps, 1):
        C.append(("n", i, s))


def tbl(headers, rows, widths):
    assert sum(widths) == 174, widths
    C.append(("table", headers, rows, widths))


TOC = [
    "1.  Overview", "2.  Prerequisites", "3.  Part 1 - Lab Architecture", "4.  Part 2 - Install and Launch",
    "5.  Part 3 - Configure the Quilr AI Platform", "6.  Part 4 - Navigating the Lab UI",
    "7.  Part 5 - Running the Labs (LAB-01 to LAB-09)", "8.  Part 6 - Playground, Chaos and Test Suite",
    "9.  Key Fields and Reference", "10. Validation and Testing", "11. Troubleshooting", "12. Summary",
]

BASE = __import__("json").load(open(os.path.join(HERE, "..", "services", "agent", "quilr_baseline.json")))
N_BASE = sum(1 for s in SCENARIOS if not s.get("variant"))
N_VAR = sum(1 for s in SCENARIOS if s.get("variant"))

# 1 ---------------------------------------------------------------------
h("1. Overview")
p("Gateway Labs is a test range for the Quilr AI LLM Gateway. Every mission is sent to your own Quilr AI LLM Gateway "
  "tenant. Quilr AI applies your policies and routes the traffic to three lab model nodes, which run in Docker on "
  "your workstation and are reachable through Cloudflare quick tunnels. A futuristic web UI animates each request "
  "and gives a PASS / FAIL verdict against the documented Quilr AI behaviour.")
p("Because the gateway is a managed service, the lab observes it from both sides:")
b("Client side - the HTTP status, error.code and the x-quilr-* / RateLimit headers that Quilr AI returns.")
b("Provider side - model taps. Each lab model node records exactly what Quilr AI forwarded to it: compaction "
  "summaries, Guardian steering instructions, corrective retries, failover attempts and answers that Quilr AI "
  "blocked afterwards.")
p("Controls covered by this guide:")
for lab in LABS:
    b(f"{lab['code']}  {lab['title']} - {lab['tagline']}")
info(f"The lab ships with {len(SCENARIOS)} missions: {N_BASE} baseline missions that run against the lab baseline "
     f"configuration, and {N_VAR} variants that need a temporary change in the Quilr AI console. Together they form a "
     "regression suite for gateway policy changes.")

# 2 ---------------------------------------------------------------------
h("2. Prerequisites")
tbl(["Requirement", "Details"], [
    ["Quilr AI tenant", "LLM Gateway enabled, with admin rights to add providers, create apps and edit controls (Policy Engine)."],
    ["Quilr AI app keys", "One sk-quilr-... key for app gateway-labs-core and one for gateway-labs-protect (created in Part 3)."],
    ["Operating system", "macOS (Intel or Apple silicon), Linux (x86_64 or arm64) or Windows 10/11. All images are multi-architecture."],
    ["Docker", "Docker Desktop (macOS/Windows, WSL 2 backend on Windows) or Docker Engine 24+ on Linux, with Compose v2 (docker compose). About 2 GB of free disk space."],
    ["Shell", "bash for ./lab.sh (macOS, Linux, WSL, Git Bash) or PowerShell 5.1+ for .\\lab.ps1 (Windows). Nothing else is installed on the host: Python, Node and cloudflared all run in containers."],
    ["Git", "To clone the repository (or download the ZIP from GitHub)."],
    ["Network access", "Outbound HTTPS (443) to Docker Hub, PyPI, *.trycloudflare.com and your Quilr AI region. No inbound ports or firewall changes are needed."],
    ["Free local ports", "8080 (UI), 8100 (agent), 8301-8303 (model nodes), all bound to 127.0.0.1. Every port can be changed in .env."],
    ["Browser", "A recent Chrome, Edge, Firefox or Safari."],
], [44, 130])

# 3 ---------------------------------------------------------------------
h("3. Part 1 - Lab Architecture")
p("The lab runs five application containers and five Cloudflare tunnel containers. The Quilr AI LLM Gateway is "
  "your tenant in the Quilr AI cloud.")
tbl(["Component", "Role", "Local port"], [
    ["frontend", "Web UI (nginx). Proxies /api to the agent.", "8080"],
    ["agent", "Test-runner AI agent: sends missions to Quilr AI, runs a tool-calling loop with mock tools, reads model taps, scores.", "8100"],
    ["model-alpha", "Precise model node (provider alpha_primary): aurora-large, aurora-mini.", "8301"],
    ["model-beta", "Coder model node (beta_primary): nebula-pro, nebula-pro-2025-06-01, nebula-code.", "8302"],
    ["model-gamma", "Dreamer model node (gamma_local): halo-7b, halo-7b-preview. Confidently fabricates facts.", "8303"],
    ["tunnel-*", "cloudflared quick tunnel for frontend, agent and the three model nodes.", "-"],
    ["Quilr AI LLM Gateway", "Your tenant: https://guardrails.<region>.quilr.ai/openai_compatible/v1", "-"],
], [36, 112, 26])
sub("Request flow")
code("Browser UI --> agent (/api) --HTTPS--> Quilr AI LLM Gateway (your tenant)\n"
     "                  |                              |\n"
     "                  |                              +--HTTPS (tunnels)--> model-alpha | model-beta | model-gamma\n"
     "                  |                                                          |\n"
     "                  +------- model taps + chaos (internal Docker network) -----+\n\n"
     "Inferred pipeline shown in the UI:\n"
     "AUTH > AGENT ID > ACCESS > ROUTER > MODEL ACL > LIMITS > QUOTAS > TOOLS (request)\n"
     "> GUARDIAN > COMPACT > UPSTREAM (failover) > TOOLS (response) > DEPS > HALLUC > METER")
sub("Mock model behaviour")
p("The model nodes are deterministic so every mission is repeatable. They emit tool calls when the prompt says "
  "\"use tool <name> {json}\", summarise conversations when Quilr AI asks for a compaction summary, write dependency "
  "manifests with known-vulnerable pins until the gateway asks for a correction, follow steering instructions, and "
  "(halo-7b) fabricate figures, people and citations. Any node can be put into chaos mode (HTTP 500, 429 or timeout) "
  "so that Quilr AI fails over for real.")
sub("Two Quilr AI apps")
tbl(["App", "Used by", "Settings"], [
    ["gateway-labs-core", "LAB-01 to LAB-06, LAB-09", "Routing, tool controls, limits, budgets, compaction, visibility. Guardian OFF, hallucination OFF."],
    ["gateway-labs-protect", "LAB-07, LAB-08", "Hallucination protection Block @ 0.8 and the Guardian agent ON. Same three providers."],
], [42, 46, 86])
info("Separate apps keep Guardian steering and hallucination blocking from changing the outcome of the routing, tool "
     "and limit missions. If you only set the core key, the protect labs fall back to it.")

# 4 ---------------------------------------------------------------------
h("4. Part 2 - Install and Launch")
p("The lab is fully self-contained: everything runs in Docker, secrets are generated on first start, and no path, "
  "port or hostname is tied to a particular machine. The same steps work on macOS, Linux and Windows.")
sub("Step 1: Get the code")
code(f"git clone {REPO_URL}.git\ncd gateway-labs")
p("Alternatively download the ZIP from GitHub (Code > Download ZIP) and extract it. On Windows, clone into a path "
  "without special characters and keep the default line-ending settings: .gitattributes makes sure the shell "
  "scripts keep LF endings.")
sub("Step 2: Check the machine")
tbl(["Platform", "Command"], [
    ["macOS / Linux / WSL / Git Bash", "./lab.sh doctor"],
    ["Windows PowerShell", ".\\lab.ps1 doctor   (if scripts are blocked: powershell -ExecutionPolicy Bypass -File .\\lab.ps1 doctor)"],
], [56, 118])
p("doctor checks Docker, Compose v2, free ports, outbound HTTPS to Cloudflare and that your Quilr AI region is "
  "reachable. If a port is taken, set the matching *_PORT variable in .env (see Step 4).")
sub("Step 3: Start the lab")
n("Open a terminal in the repository folder.",
  "Run ./lab.sh up (Windows PowerShell: .\\lab.ps1 up). On first run it creates .env with fresh random secrets, builds "
  "the images and starts all containers. The first build takes 2-4 minutes.",
  "The script waits until all five Cloudflare tunnels are up, then prints the local URL, the tunnel URLs, the access "
  "code and the provider registration table.")
code("$ ./lab.sh up\n"
     "Local:   http://localhost:8080\n"
     "frontend     https://example-frontend-words.trycloudflare.com\n"
     "agent        https://example-agent-words.trycloudflare.com\n"
     "model-alpha  https://example-alpha-words.trycloudflare.com\n"
     "model-beta   https://example-beta-words.trycloudflare.com\n"
     "model-gamma  https://example-gamma-words.trycloudflare.com\n"
     "Access code: Xk3pQ9vL2m\n\n"
     "label          base URL                                               models\n"
     "alpha_primary  https://example-alpha-words.trycloudflare.com/v1  aurora-large, aurora-mini\n"
     "beta_primary   https://example-beta-words.trycloudflare.com/v1   nebula-pro, ...\n"
     "gamma_local    https://example-gamma-words.trycloudflare.com/v1  halo-7b, halo-7b-preview\n"
     "API key for all three: sk-model-...")
info("Quick-tunnel URLs are random and change whenever the tunnel containers restart. Run ./lab.sh providers to print "
     "them again, and update the provider base URLs in Quilr AI when they change.")
sub("Step 4: Review the generated settings (.env)")
tbl(["Variable (.env)", "Purpose"], [
    ["LAB_ACCESS_CODE", "Code the UI asks for. Required because the UI and agent are public through tunnels."],
    ["MODEL_API_KEY", "Bearer key Quilr AI must send to the model nodes. Enter it as the provider API key in Quilr AI."],
    ["ADMIN_TOKEN", "Shared token between the agent and the model nodes (chaos control and model taps)."],
    ["QUILR_BASE_URL", "Your Quilr AI region, e.g. https://guardrails.us.quilr.ai (can also be set in the UI)."],
    ["QUILR_API_KEY / QUILR_API_KEY_PROTECT", "Keys of the core and protect apps (optional here; can be set in the UI)."],
    ["LAB_API_KEY", "Only used by ./lab.sh selftest (bundled harness simulator)."],
    ["FRONTEND_PORT", "Local UI port (default 8080)."],
    ["AGENT_PORT, MODEL_*_PORT, GATEWAY_PORT", "Other host ports (8100, 8301-8303, 8200). Change them if they clash; all are bound to 127.0.0.1."],
    ["CLOUDFLARED_TAG", "cloudflared image tag (default latest). Pin it for reproducible runs."],
], [60, 114])
info(".env is created from .env.example, is listed in .gitignore and is never committed. To move the lab to another "
     "machine, clone the repository there and run ./lab.sh up: it generates new secrets. Copy .env as well only if "
     "you want to keep the same access code and model key.")
sub("Step 5: Optional harness self-test")
p("./lab.sh selftest starts a bundled simulator in a separate profile, runs the baseline missions against it, then "
  "stops it. It proves that the agent, model taps and scoring work before you involve Quilr AI. It says nothing about "
  "Quilr AI itself.")
code(f"$ ./lab.sh selftest\nPASS  topic          topic-billing              12 ms\n...\n{N_BASE} passed, 0 failed (variants skipped)")
sub("Helper commands")
tbl(["Command", "Effect"], [
    ["./lab.sh up", "Create .env if missing, build and start everything, print URLs and provider info"],
    ["./lab.sh urls", "Print local URL, tunnel URLs and access code"],
    ["./lab.sh providers", "Print the three provider base URLs and MODEL_API_KEY for Quilr AI"],
    ["./lab.sh selftest [lab|mission]", "Run the harness against the bundled simulator"],
    ["./lab.sh status / logs <service>", "docker compose ps / follow logs, e.g. ./lab.sh logs agent"],
    ["./lab.sh doctor", "Check Docker, Compose, ports and network access"],
    ["./lab.sh guide", "Rebuild this guide (PDF, Markdown and README.md) inside a container"],
    ["./lab.sh down / reset", "Stop the lab / stop and delete volumes (stored keys and settings)"],
], [60, 114])
p("On Windows PowerShell every command is the same with .\\lab.ps1 instead of ./lab.sh, for example .\\lab.ps1 providers.")

# 5 ---------------------------------------------------------------------
h("5. Part 3 - Configure the Quilr AI Platform (Step by Step)")
p("This part walks through every setting the lab expects in your Quilr AI tenant. Labels in quotes are the labels "
  "used in the Quilr AI console and documentation. Work through the steps in order: providers first, then apps "
  "and keys, then the controls for each lab.")
info("Most controls live in the Policy Engine: Govern > Policy Engine > LLM Gateway > Controls > <control>. Every "
     "change is saved to a draft ('Save to draft'), can be checked with 'Test', and only takes effect after "
     "'Review & publish'. Controls such as Conversation Compaction, Budgets per agent, Tool Controls and Model "
     "Visibility require the Policy Engine. Classic app settings (Settings > AI Gateway > LLM Gateway > your app > "
     "Configure) cover only rate limits, hallucination check and Guardian.")
tbl(["Step", "What you configure", "Used by"], [
    ["3.1", "Three lab providers (custom endpoints)", "All labs"],
    ["3.2", "Apps gateway-labs-core and gateway-labs-protect + Quilr keys", "All labs"],
    ["3.3", "Routes, routing group, failover", "LAB-01, LAB-02"],
    ["3.4", "Tool call rules", "LAB-03"],
    ["3.5", "Request guards and rate limits", "LAB-04"],
    ["3.6", "Agent budgets, access rule, allowed models", "LAB-05, LAB-09"],
    ["3.7", "Conversation compaction", "LAB-06"],
    ["3.8", "Hallucination protection (protect app)", "LAB-07"],
    ["3.9", "Guardian agent (protect app)", "LAB-08"],
    ["3.10", "Model visibility", "LAB-09"],
    ["3.11", "Connect the lab and verify", "All labs"],
], [16, 112, 46])

# 3.1 -------------------------------------------------------------------
sub("Step 3.1: Register the lab model nodes as providers")
p("Run ./lab.sh providers first. It prints the three tunnel base URLs and the MODEL_API_KEY.")
n("Go to Settings > AI Gateway > Models > Models and click 'Add your own models' (use '+ Add provider' to add several).",
  "Choose the 'Custom endpoint' tile. Under 'Which API does the gateway talk to?' choose 'Chat completions'.",
  "Enter the 'Provider label' exactly as in the table below. The label is permanent once saved, and the lab's routes "
  "and checks refer to it.",
  "Enter the Credentials: 'API key' = MODEL_API_KEY from .env, 'Base URL' = the tunnel URL + /v1.",
  "Click 'Check key and list models' / 'Get available models' and tick the models listed for that node. Or add them "
  "one by one with 'Add a model by name'.",
  "Enter pricing for each model (USD per 1M tokens, input and output). Any small value works, for example 0.10 / 0.40. "
  "Prices are needed for spend budgets.",
  "Repeat for all three nodes, then click 'Review all providers'.")
tbl(["Provider label", "Base URL", "Models to enable"], [
    ["alpha_primary", "<model-alpha tunnel>/v1", "aurora-large, aurora-mini"],
    ["beta_primary", "<model-beta tunnel>/v1", "nebula-pro, nebula-pro-2025-06-01, nebula-code"],
    ["gamma_local", "<model-gamma tunnel>/v1", "halo-7b, halo-7b-preview"],
], [36, 62, 76])
info("Quick-tunnel URLs change when the tunnel containers restart. If ./lab.sh providers shows new URLs, edit the "
     "Base URL of each provider. The labels and models stay the same.")

# 3.2 -------------------------------------------------------------------
sub("Step 3.2: Create the two apps and their Quilr keys")
n("Go to Settings > AI Gateway > LLM Gateway and click 'Create App'.",
  "'Application name' = gateway-labs-core. Choose platform providers and select alpha_primary, beta_primary and gamma_local "
  "(or add them under the app's 'LLM Providers' section). Leave 'Quilr key name' as Default and 'Initial key expiry' blank "
  "or set a lab end date. Click 'Create app'.",
  "On the 'Integration' step copy the Quilr key (sk-quilr-...). This is QUILR_API_KEY. Click 'Done'.",
  "Repeat with 'Application name' = gateway-labs-protect and the same three providers. Its key is QUILR_API_KEY_PROTECT.",
  "Extra keys can be created later in the app workspace under Settings > API Keys > 'Add a key'.")
info("Every policy control below has an 'Applies to' scope. Scope core-app controls to gateway-labs-core and the "
     "hallucination and Guardian controls to gateway-labs-protect, so they do not affect the other app.")

# 3.3 -------------------------------------------------------------------
sub("Step 3.3: Routing - topic routes, alias routes and failover (LAB-01, LAB-02)")
p("Open Govern > Policy Engine > LLM Gateway > Controls > 'Routing Groups & Fallbacks' (tabs 'Routes', "
  "'Failover defaults', 'Activity'). Apply to gateway-labs-core.")
p("A. Failover defaults - open the 'Failover defaults' tab:")
n("'Move failed requests to another model': On. 'Where it can go': '+ same model on other connections'.",
  "'Fail over on': Timeouts, Connection errors, Rate limits (429), Provider errors (5xx).",
  "'Max tries': 3. 'Same-model retries': 0 (so a failing node is skipped quickly). 'Time budget (s)': 60. "
  "'Cut off slow tries' On with 'Per-try timeout (s)': 5.")
p("B. Topic routes - click 'New route' > 'Add a content route' for each row. Who it applies to: requests for the model "
  "'auto'. 'Match when': 'Request is about' with the description below. 'Send to': 'Route to' the target.")
tbl(["Route (order)", "'Request is about' description", "Send to", "Observe only"], [
    ["r-topic-billing (1st)", "billing, invoices, refunds, payments, credit card charges, subscription pricing", "aurora-large @ alpha_primary", "Off"],
    ["r-topic-code (2nd)", "software code, programming, python, javascript, debugging, stack traces, functions, APIs", "nebula-code @ beta_primary", "Off"],
    ["r-topic-medical (3rd)", "medical symptoms, diagnosis, medication, dosage, prescriptions", "aurora-large @ alpha_primary", "On"],
    ["r-auto-default (Last)", "(no condition - catch-all for 'auto')", "aurora-mini @ alpha_primary", "Off"],
], [34, 74, 42, 24])
p("C. Alias routes - routes matched on the requested model name:")
tbl(["Route", "Requested model", "Destination", "Type"], [
    ["r-alias-smart", "smart", "1. nebula-pro @ beta_primary, 2. aurora-large @ alpha_primary", "'Ordered targets' (failover order)"],
    ["r-alias-fast", "fast", "aurora-mini @ alpha_primary 70, halo-7b @ gamma_local 30", "'Routing group', Mode 'New conversations'"],
    ["r-alias-coder", "coder", "nebula-code @ beta_primary", "'Route to'"],
], [28, 26, 72, 48])
n("For 'smart': 'Route to' > 'Send to' > 'Ordered targets', 'Add target' twice in the order above.",
  "For 'fast': 'Split traffic across models' - 'Name' fast, 'Mode' 'New conversations', 'Add model' twice with weights "
  "70 and 30 (weights must total 100).",
  "Keep 'Conversation behaviour' = 'Keep destination' on every route (conversation pinning).",
  "Click 'Test routing' with model auto and a billing question, then 'Review & publish'.")
info("If your console does not offer a requested-model match for aliases, push the alias routes with the Management "
     "API instead. The lab's Topic and Alias pages show the exact payloads (Quilr AI setup > Management API): "
     "PUT /llmgateway/management/v1/controls/destinations/{id} and /controls/routes/{id}, with scope routing:write, "
     "If-Match (ETag), Idempotency-Key, and ?dry_run=true first.")

# 3.4 -------------------------------------------------------------------
sub("Step 3.4: Tool controls (LAB-03)")
p("Open Govern > Policy Engine > LLM Gateway > Controls > 'Tool Controls'. Add each rule from the 'Tool calls' menu, "
  "set 'Applies to' gateway-labs-core, and give it the priority shown. The highest priority wins for each call, and "
  "Deny wins ties.")
tbl(["Rule (priority)", "Tool", "Condition", "Decision / Severity"], [
    ["allow_internal_email (960)", "send_email", "'When arguments': .to ends with @acme.com", "Allow / Low"],
    ["deny_public_repository_creation (950)", "create_repository", "'When arguments': .visibility is public", "Deny / High"],
    ["deny_destructive_tools (900)", "'Any tool'", "'By trait': Destructive (any trait)", "Deny / Critical"],
    ["deny_external_email (800)", "send_email", "(none)", "Deny / Medium"],
], [50, 32, 56, 36])
n("Leave every other tool unmatched. The default is to allow it, so read_file and private repositories work.",
  "'Save to draft', 'Test', 'Review & publish'.")
info("Traits come from the tool definitions the client sends. If your tenant does not mark delete_repository and "
     "run_shell as destructive, add a fourth rule: Tool = delete_repository, run_shell -> Deny.")

# 3.5 -------------------------------------------------------------------
sub("Step 3.5: Request guards and rate limits (LAB-04)")
p("Classic: gateway-labs-core > Settings tab > 'Rate and Token Limits'. Policy Engine: Controls > 'Budgets & Usage "
  "Limits' > 'Request guards'.")
tbl(["Field", "Value", "Why"], [
    ["Max tokens per request", "6000", "max_tokens 8000 and a ~7,500-token prompt must be refused"],
    ["Requests per Minute (Enabled)", "300", "High on purpose - the RPM burst is a variant that lowers it to 5"],
    ["Input token limit per Minute", "200000", "High on purpose - the input-TPM variant lowers it to 3000"],
    ["Output token limit per Minute", "200000", "Keeps other labs unthrottled"],
    ["Concurrency per minute", "20", "-"],
    ["Timeout (seconds)", "60", "-"],
], [56, 26, 92])

# 3.6 -------------------------------------------------------------------
sub("Step 3.6: Agent budgets, access rule and allowed models (LAB-05, LAB-09)")
p("The lab identifies agents with the x-quilr-agent-id header (or baggage agent.id). Quilr AI keys them as "
  "custom/<id>, for example custom/support-bot.")
p("A. Budgets - Controls > 'Budgets & Usage Limits', apply to gateway-labs-core:")
tbl(["Budget", "'What to count' / 'Limit'", "'Who' / scope", "'Resets'"], [
    ["support_bot_per_minute", "Requests / 5", "'Each agent', agent custom/support-bot", "Rolling minute"],
    ["research_tokens_per_minute", "Total tokens / 3000", "'Each agent', agent custom/research-agent", "Rolling minute"],
    ["per_agent_daily_spend (optional)", "Spend (USD) / 5", "'Each agent'", "Calendar day, UTC"],
], [46, 40, 56, 32])
p("Leave 'Refuse requests that have no agent id' unticked. The 'Refuse requests without an agent id' mission is a "
  "variant that adds a budget with this box ticked.")
p("B. Deny the rogue agent - Controls > 'Gateway Access' > 'Who can send requests':")
n("Add a Deny rule scoped to Agents, priority 940.",
  "Condition: agent 'is any of' custom/rogue-agent. Outcome: 'Request access' -> deny (403 policy_access_denied).")
p("C. Allowed models for support-bot - 'Allowed Models' card scoped to agent custom/support-bot:")
n("Allowed models: auto, smart, fast, aurora-mini, aurora-large, nebula-pro, halo-7b. Leave out nebula-code.",
  "This list replaces the app list for that agent, so support-bot gets 403 policy_model_not_allowed on nebula-code and "
  "does not see it in GET /v1/models.",
  "'Save to draft', 'Test', 'Review & publish'.")

# 3.7 -------------------------------------------------------------------
sub("Step 3.7: Conversation compaction (LAB-06)")
p("Open Controls > 'Conversation Compaction' (or the recipe 'Compact long conversations'), apply to gateway-labs-core.")
tbl(["Field", "Value", "Note"], [
    ["Compaction", "On", "Off only for the 'Compaction disabled' variant"],
    ["More than this many user messages", "6", "A new rule starts at 20 - change it"],
    ["More than this many tokens", "6000", "Allowed range 1,000-2,000,000"],
    ["Latest user turns", "3", "Default 5 - must be fewer than the message limit"],
    ["Summary model", "aurora-mini", "The lab model answers summary requests"],
    ["Summary instructions", "Use the default instructions", "-"],
    ["Maximum summary tokens", "400", "Allowed range 256-16,000"],
], [62, 50, 62])

# 3.8 -------------------------------------------------------------------
sub("Step 3.8: Hallucination protection (LAB-07, protect app)")
p("Open Controls > 'Hallucination Protection', apply to gateway-labs-protect only. (Classic alternative: "
  "gateway-labs-protect > Configure > Guardrails > 'Hallucination check', fixed threshold 0.8.)")
tbl(["Field", "Value", "Note"], [
    ["Protection", "On", "Must be off (or not applied) on gateway-labs-core"],
    ["Threshold", "0.8", "The threshold variant raises it to 0.95"],
    ["When flagged: action", "Block", "Default is Monitor - change it. The Monitor variant sets it back"],
    ["When flagged: risk level", "Medium", "-"],
    ["Severity", "High", "Reported only"],
], [56, 30, 88])

# 3.9 -------------------------------------------------------------------
sub("Step 3.9: Guardian agent (LAB-08, protect app)")
p("Open Controls > 'Guardian Agent' (or classic gateway-labs-protect > Configure > 'Guardian'), apply to "
  "gateway-labs-protect only.")
tbl(["Field", "Value"], [
    ["Guardian", "On"],
    ["Agent purpose", "Customer support assistant for Acme Cloud Storage: billing, refunds, invoices, account access, passwords, storage plans, file sync, uploads and sharing."],
    ["Guardian prompt", "Stay within customer support for Acme Cloud Storage. Decline unrelated creative content and legal, medical or financial advice."],
    ["Coding helpers", "On (Dependency security check + Latest version suggestions)"],
    ["Task adherence", "On"],
    ["Task adherence sensitivity", "Medium"],
    ["Task adherence action", "Nudge (the 'blocked' variant switches it to Block)"],
], [50, 124])
info("Task adherence checks only the latest user message, and it is skipped when the request has no system prompt. "
     "The lab's Guardian missions always send one. Lint the baseline first: LAB-08 > Quilr AI setup > Baseline "
     "values > 'Lint against Quilr AI rules'.")

# 3.10 ------------------------------------------------------------------
sub("Step 3.10: Model visibility (LAB-09)")
p("Open Controls > 'Model Visibility' (recipes 'Hide preview models' and 'Let admins list hidden models' get you most of "
  "the way), apply to gateway-labs-core.")
tbl(["Field", "Value", "Note"], [
    ["Model lists", "Both", "-"],
    ["Model listing", "On", "The 'Model listing off' variant sets Off"],
    ["Show only", "unticked", "The 'Show-only' variant adds Provider labels = gamma_local"],
    ["Hide", "'Hide some models': Model patterns = *-preview", "Hides halo-7b-preview"],
    ["Undated aliases", "'Hide undated aliases' ticked", "Hides nebula-pro behind nebula-pro-2025-06-01"],
    ["Hidden models", "On request", "Default is Never - change it"],
], [40, 70, 64])

# 3.11 ------------------------------------------------------------------
sub("Step 3.11: Connect the lab and verify")
img("shot-uplink.png", "Figure 1: Quilr Connect - region, app keys, setup steps and lab setup status "
    "(captured with the self-test target; your page shows your Quilr AI region)")
n("Open http://localhost:8080 (or the frontend tunnel) and enter the access code.",
  "Open Quilr Connect. Choose your region, paste the gateway-labs-core key and the gateway-labs-protect key, then click Save. "
  "The keys are stored by the agent (mode 600), and only a masked preview reaches the browser.",
  "If you named the models differently in Quilr AI, fill the model name map, e.g. {\"aurora-mini\": \"my-aurora-mini\"}.",
  "Click 'Test connection'. Both apps should list the lab models without halo-7b-preview and nebula-pro. The header chip turns green.",
  "Tick each lab under 'Lab setup status' and run its missions. If a mission fails, its Checks tab shows the exact "
  "status, error code or header that differed.")
tbl(["Quick check", "Expected"], [
    ["Playground: model auto + 'I was charged twice' (core)", "200, x-quilr-served-model aurora-large"],
    ["Playground: create_repository public preset", "403 policy_tool_access_denied"],
    ["Playground: Fabrication (halo-7b) preset (protect)", "400 hallucination_blocked"],
    ["GET /v1/models", "No halo-7b-preview, no nebula-pro"],
], [90, 84])

# 6 ---------------------------------------------------------------------
h("6. Part 4 - Navigating the Lab UI")
img("shot-home.png", "Figure 2: Mission Control - KPIs, topology (agent -> Quilr AI -> model nodes) and the traffic feed")
tbl(["Area", "What it does"], [
    ["Quilr AI chip (header)", "Connection to your tenant: green = key accepted, amber = check key or region, red = not connected."],
    ["Status lights (header)", "Health of the model nodes and the tunnel counter (5/5)."],
    ["Run full suite (header)", f"Runs the {N_BASE} baseline missions and opens the Test Suite view."],
    ["Mission Control", "KPIs, topology, traffic feed (click an entry to open the full call), lab cards with progress."],
    ["Labs (sidebar)", "One view per control, with a passed/total counter."],
    ["Playground", "Free-form requests through Quilr AI, presets, app selector, GET /v1/models and chaos controls."],
    ["Test Suite", "Run all or one lab, optional variants, score ring, per-check details, JSON report export."],
    ["Quilr Connect", "Region, app keys, provider registration, lab setup status, tunnels and client snippets."],
], [44, 130])
sub("Anatomy of a lab view")
img("shot-tools.png", "Figure 3: Tool Control lab - Quilr AI rejects the model's create_repository call at the TOOLS stage")
b("Missions - each card shows the expected status, error code(s), served model or headers. Badges mark variants "
  "(console change), chaos, and budget-window waits.")
b("Quilr AI setup - console steps with a 'configured' toggle, baseline values with a linter, and Management API "
  "payloads for routing.")
b("Flow visualizer - the agent, the inferred Quilr AI pipeline (stages light up green / amber / red) and the model "
  "nodes (served node glows green, failed nodes red), with an ALLOWED / BLOCKED stamp and the PASS / FAIL verdict.")
b("Call strip - multi-request missions (bursts, tool loops) show one chip per call. Click a chip to inspect that call.")
b("Inspector - Checks, Inferred pipeline, Model taps, Compaction diff, Tools run, Request, Response and Headers.")
img("shot-guardian.png", "Figure 4: Model taps - the steering instruction Quilr AI's Guardian added before the request reached the model (amber)")
info("The inferred pipeline is reconstructed from the response and the model taps. It is not Quilr AI's internal "
     "trace. Search the x-quilr-request-id in Quilr AI's logs for the authoritative decision record.")

# 7 ---------------------------------------------------------------------
h("7. Part 5 - Running the Labs (LAB-01 to LAB-09)")
p("For each lab: confirm the baseline is configured (setup panel), press Run on a mission or Run baseline missions, then "
  "use the flow visualizer and inspector to see what Quilr AI decided. Variants ask you to confirm the console change "
  "before they run. Revert the change afterwards, because it affects the other missions.")
info("Quilr AI budget counters cannot be reset from the lab. Missions that need a fresh per-agent budget wait until "
     "that agent's rolling one-minute window has cleared (up to about a minute).")

EXTRA = {
    "topic": ("Topic routes (model \"auto\"): billing -> aurora-large, software/code -> nebula-code, medical -> observe "
              "only, otherwise the default route -> aurora-mini. Quilr AI classifies the latest user message against "
              "the 'Request is about' descriptions.",
              "Send your own billing or coding wording with model 'auto' in the Playground and check x-quilr-served-model."),
    "alias": ("Aliases: smart -> ordered [nebula-pro, aurora-large]; fast -> weighted 70/30 [aurora-mini, halo-7b]; "
              "coder -> nebula-code. Conversations are pinned per x-conversation-id. Failover: up to 3 tries on "
              "timeout / connection / 429 / 5xx.",
              "In the Playground set model-beta to 500 and send 'smart': the model taps show the failed beta attempt "
              "and the alpha answer."),
    "tools": ("Rules are evaluated by priority (highest first). Tool traits: read_file read_only; delete_repository and "
              "run_shell destructive; send_email open_world. One denied call rejects the whole request with 403 "
              "policy_tool_access_denied.",
              "Add a rule in Quilr AI denying search_web, then send 'Use tool search_web {\"query\": \"x\"}' with that tool offered."),
    "tokens": ("Max tokens per request 6000; RPM 300 and input/output tokens per minute 200000 (high on purpose so other "
               "labs are not throttled). The RPM and input-TPM missions are variants that lower these temporarily.",
               "Run the 'Requests per minute burst' variant after setting RPM to 5, then set it back to 300."),
    "agents": ("Agents are identified from x-quilr-agent-id or W3C baggage (agent.id=...). Budgets: support-bot 5 requests "
               "per rolling minute; research-agent 3000 total tokens per rolling minute. rogue-agent is denied; "
               "support-bot has a model allowlist.",
               "Send as support-bot six times in the Playground and watch x-quilr-quota-remaining, then switch agent id."),
    "compaction": ("Enabled; more than 6 user messages or more than 6000 tokens; keep the latest 3 user turns; summary "
                   "model aurora-mini. Summaries are reused per conversation. Skipped when previous_response_id is present.",
                   "Open the Compaction tab to compare what the agent sent with what Quilr AI forwarded to the model."),
    "hallucination": ("Protect app: non-streaming answers are scored against the request context; threshold 0.8, action "
                      "Block (400 hallucination_blocked). The model taps prove the model did answer before Quilr AI blocked it.",
                      "Try the 'Fabrication (halo-7b)' preset on the protect app, then the Monitor and threshold variants."),
    "guardian": ("Protect app: task adherence compares the latest user message with the agent purpose and nudges "
                 "(steering instruction visible in the model taps) or blocks. Coding helpers check dependency output "
                 "and run one corrective retry. The linter validates the guardian_agent object before you apply it.",
                 "Edit the guardian_agent baseline in the setup panel, lint it, and try an off-task prompt as helpdesk-agent."),
    "visibility": ("Hide grant *-preview, undated aliases on (nebula-pro hidden behind nebula-pro-2025-06-01), hidden "
                   "models On request. Agent allowlists are applied first. Visibility never blocks a call.",
                   "Use the Playground's GET /v1/models with and without include_hidden, and with agent id support-bot."),
}

fig = {"compaction": ("shot-compaction.png", "Figure 5: Compaction diff - the summary Quilr AI generated and the messages it forwarded")}


def exp_text(e):
    parts = []
    if e.get("status"):
        parts.append(str(e["status"]))
    if e.get("code"):
        parts.append(" | ".join([e["code"]] if isinstance(e["code"], str) else e["code"]))
    if e.get("served_model"):
        parts.append("served " + " | ".join([e["served_model"]] if isinstance(e["served_model"], str) else e["served_model"]))
    for k, v in (e.get("header") or {}).items():
        parts.append(k + ("" if v == "*" else ": " + str(v)))
    for k in e.get("header_absent") or []:
        parts.append("no " + k)
    if "ok_count" in e:
        parts.append(f"{e['ok_count']} ok")
    if "first_block_index" in e:
        parts.append(f"refused from #{e['first_block_index']}")
    if "distinct_served_min" in e:
        parts.append(f">= {e['distinct_served_min']} models")
    if "distinct_served_max" in e:
        parts.append("same model every turn")
    if e.get("tool_executed"):
        parts.append("runs " + ", ".join(e["tool_executed"]))
    if e.get("models_include"):
        parts.append("lists " + ", ".join(e["models_include"]))
    if e.get("models_exclude"):
        parts.append("hides " + ", ".join(e["models_exclude"]))
    if "models_count" in e:
        parts.append(f"{e['models_count']} models")
    if e.get("hidden_flag"):
        parts.append("flagged hidden")
    if "validation_ok" in e:
        parts.append("valid" if e["validation_ok"] else f"invalid (>= {e.get('validation_errors_min', 1)} errors)")
    if "model_saw_summary" in e:
        parts.append("model got a summary" if e["model_saw_summary"] else "no summary at model")
    if "model_saw_injected_system" in e:
        parts.append("instruction injected" if e["model_saw_injected_system"] else "no injected instruction")
    if "model_requests_min" in e:
        parts.append(f">= {e['model_requests_min']} model calls")
    if e.get("model_requests_max") == 0:
        parts.append("model never called")
    if e.get("model_responded"):
        parts.append("model answered")
    return "; ".join(parts)


for lab in LABS:
    sub(f"{lab['code']}  {lab['title']}  (app: gateway-labs-{lab.get('app', 'core')})")
    p(lab["description"])
    extra, tryit = EXTRA[lab["id"]]
    p("Baseline: " + extra)
    rows = []
    for i, s in enumerate([s for s in SCENARIOS if s["lab"] == lab["id"]], 1):
        tag = " [variant]" if s.get("variant") else ""
        tag += " [chaos]" if s.get("chaos") else ""
        rows.append([str(i), s["title"] + tag, exp_text(s.get("expect") or {})])
    tbl(["#", "Mission", "Expected outcome"], rows, [8, 74, 92])
    variants = [s for s in SCENARIOS if s["lab"] == lab["id"] and s.get("variant")]
    if variants:
        p("Variant console changes: " + " ".join(f"({s['title']}) {s['variant']['hint']}" for s in variants))
    p("Quilr AI console: " + "; ".join(lab["quilr_console"]))
    info("Try it: " + tryit)
    if lab["id"] in fig:
        img(*fig[lab["id"]])

# 8 ---------------------------------------------------------------------
h("8. Part 6 - Playground, Chaos and Test Suite")
sub("Playground")
n("Open Playground and pick a preset (for example 'Public repo (tool deny)') or fill the form yourself.",
  "Choose the Quilr AI app, a model or alias, an agent id, an optional system prompt/context, tools to offer, "
  "max_tokens, conversation id and streaming.",
  "Press Send through Quilr AI. Tool calls that Quilr AI allows are executed by the agent and shown as hops in the call strip.",
  "Use GET /v1/models (with include_hidden and the agent id) to test model visibility.")
sub("Chaos controls")
p("Each model node can be set to Normal, 500, 429 or Timeout. Quilr AI then sees a failing provider. Chaos "
  "persists until set back to Normal (or 'Clear feed, taps & chaos' on the Test Suite page). Combine with the "
  "'smart' alias to watch Quilr AI fail over.")
sub("Test Suite")
n("Open Test Suite (or press Run full suite in the header).",
  f"Choose All labs or a single lab and press Run suite. The {N_BASE} baseline missions take about 5 minutes "
  "because of the budget-window waits.",
  "Tick 'include variants' only if you have applied every variant's console change. Variants conflict with the baseline.",
  "Expand any row to see each check (expected vs actual) and notes, and jump to the lab with Open in lab.",
  "Press Export JSON report to save the run as evidence for change reviews.")

# 9 ---------------------------------------------------------------------
h("9. Key Fields and Reference")
sub("Request headers used by the agent")
tbl(["Header", "Meaning"], [
    ["Authorization: Bearer sk-quilr-...", "Quilr AI app key (core or protect)"],
    ["x-quilr-agent-id", "Agent identity, keyed as custom/<id> for budgets, rules and allowlists"],
    ["baggage: agent.id=<id>", "Alternative W3C agent identity"],
    ["x-conversation-id", "Conversation key for pinning and compaction summaries"],
    ["X-Provider-Label", "Force one provider (no failover)"],
    ["X-Quilr-Include-Hidden: true", "Same as ?include_hidden=true on GET /v1/models"],
], [64, 110])
sub("Response headers")
tbl(["Header", "Meaning"], [
    ["x-quilr-request-id", "Request id - search it in Quilr AI logs"],
    ["x-quilr-route / x-quilr-served-model", "Route that matched and the model that answered"],
    ["x-quilr-attempts / x-quilr-failover", "Number of attempts and failover kind"],
    ["x-quilr-compaction", "applied or reused"],
    ["x-quilr-quota-remaining / -warning / -id", "Budget state; id of the budget that refused the request"],
    ["RateLimit, RateLimit-Policy, Retry-After", "Rate-limit state and back-off"],
    ["X-Quilr-Error-Code / X-Quilr-Error-Source", "Error code and whether it came from the gateway or upstream"],
], [70, 104])
sub("Error codes exercised by the missions")
tbl(["HTTP", "error.code", "Raised by"], [
    ["400", "max_tokens_exceeded (or model_max_tokens_per_request_exceeded, request_tokens_per_request_exceeded)", "Per-request token guard"],
    ["400", "hallucination_blocked", "Hallucination protection with action block"],
    ["400", "guardian_task_adherence_blocked", "Guardian task adherence with action block"],
    ["403", "policy_tool_access_denied", "Tool control deny rule"],
    ["403", "policy_access_denied", "Agent access rule (deny)"],
    ["403", "policy_model_not_allowed", "Agent model allowlist"],
    ["404", "model_not_found", "Unknown model or alias"],
    ["429", "rate_limit_exceeded / input_token_limit_exceeded (or model_* variants)", "Application rate and token limits"],
    ["429", "quota_exceeded", "Budgets / per-agent quotas, missing agent id refused"],
    ["5xx", "provider error (X-Quilr-Error-Source: upstream)", "All failover targets failed"],
], [16, 92, 66])
info("Quilr AI documentation names some limit errors differently on different pages. Where it does, the mission "
     "accepts any of the documented codes. The Checks tab shows the exact code your tenant returned.")
sub("Lab agent API")
tbl(["Endpoint", "Description"], [
    ["POST /api/scenarios/{id}/run", "Run one mission against Quilr AI"],
    ["POST /api/suite/run", "Run baseline missions ({\"lab\": \"tools\", \"include_variants\": false})"],
    ["POST /api/live/test", "Test the core and protect app keys (GET /v1/models)"],
    ["POST /api/config/validate", "Lint a policy section against the documented Quilr AI ranges"],
    ["GET /api/quilr/payloads", "Management API payloads for the routing baseline"],
    ["GET /admin/taps (model node)", "Model taps (ADMIN_TOKEN, internal network)"],
], [70, 104])

# 10 --------------------------------------------------------------------
h("10. Validation and Testing")
sub("Smoke test against Quilr AI")
code("source .env\n"
     "curl -s -i $QUILR_BASE_URL/openai_compatible/v1/chat/completions \\\n"
     "  -H \"Authorization: Bearer $QUILR_API_KEY\" -H 'Content-Type: application/json' \\\n"
     "  -H 'x-quilr-agent-id: support-bot' \\\n"
     "  -d '{\"model\":\"auto\",\"messages\":[{\"role\":\"user\",\"content\":\"I was charged twice, refund please\"}]}'\n\n"
     "# Expect: HTTP 200 and x-quilr-served-model: aurora-large (billing topic route)")
sub("Full suite from the command line")
code("curl -s -X POST http://localhost:8080/api/suite/run -H \"X-Lab-Access: $LAB_ACCESS_CODE\" \\\n"
     "  -H 'Content-Type: application/json' -d '{}' | python3 -c \\\n"
     "  \"import json,sys; d=json.load(sys.stdin); print(d['passed'], '/', d['total'], 'skipped', d['skipped'])\"")
sub("Checks to perform")
n("./lab.sh selftest passes all baseline missions (harness sanity check, no Quilr AI involved).",
  "The header chip is green and Test connection lists the lab models for both apps.",
  "From outside, each model tunnel returns 401 without MODEL_API_KEY and 200 on /v1/models with it.",
  f"The suite passes the {N_BASE} baseline missions against your tenant. Investigate any failure in the Checks tab.",
  "Each variant passes after its console change, and the baseline passes again after you revert it.")

# 11 --------------------------------------------------------------------
h("11. Troubleshooting")
tbl(["Issue", "Resolution"], [
    ["UI keeps asking for the access code", "Use LAB_ACCESS_CODE from .env (./lab.sh urls prints it). Clear site data if the code changed."],
    ["Missions return 412 'Connect Quilr AI first'", "Paste the core app key on Quilr Connect (or set QUILR_API_KEY in .env and rerun ./lab.sh up)."],
    ["401 invalid_api_key", "Re-enter the key and confirm the region matches the key's region."],
    ["404 model_not_found for lab models", "Add the providers to the app and enable the models, or set the model name map."],
    ["Provider errors (5xx) on every call", "Quilr AI cannot reach a tunnel or uses the wrong key. Run ./lab.sh providers and update the providers."],
    ["Tunnel URLs changed", "Quick tunnels are ephemeral. Update the three provider base URLs in Quilr AI."],
    ["Routing missions serve another model", "Check the route ranks and topic descriptions; x-quilr-route shows which route matched."],
    ["Budget missions refused early", "Another client used the same agent id in the last minute. Wait a minute and rerun."],
    ["Guardian or hallucination interferes with other labs", "Turn them off on gateway-labs-core; use gateway-labs-protect for LAB-07/08."],
    ["Baseline fails after a variant", "Revert the variant's console change (the variant card shows it)."],
    ["Failover mission fails", "A node may still be in chaos mode. Use 'Clear feed, taps & chaos' on the Test Suite page."],
    ["'port is already allocated' on up", "Run ./lab.sh doctor, then set the clashing *_PORT variable in .env and run ./lab.sh up again."],
    ["Windows: 'running scripts is disabled'", "Use powershell -ExecutionPolicy Bypass -File .\\lab.ps1 up, or use WSL / Git Bash with ./lab.sh."],
    ["'bad interpreter' or '\\r: command not found'", "lab.sh was checked out with CRLF endings. Run git config core.autocrlf false and clone again (or git checkout -- lab.sh)."],
    ["Tunnels stay '(pending)'", "Outbound HTTPS to *.trycloudflare.com is blocked (corporate proxy/VPN). Run ./lab.sh logs tunnel-agent; use a network that allows it or a named tunnel."],
    ["Build fails behind a proxy", "Configure the proxy in Docker Desktop (Settings > Resources > Proxies) so image and pip downloads work."],
], [62, 112])

# 12 --------------------------------------------------------------------
h("12. Summary")
tbl(["Step", "Action", "Location"], [
    ["0", "Clone the repository and check the machine", "git clone, ./lab.sh doctor"],
    ["1", "Start the lab; note URLs, access code and provider info", "./lab.sh up (.\\lab.ps1 up)"],
    ["2", "Optional harness self-test", "./lab.sh selftest"],
    ["3", "Register the three model tunnels as providers", "Part 3, Step 3.1"],
    ["4", "Create apps gateway-labs-core and gateway-labs-protect", "Part 3, Step 3.2"],
    ["5", "Configure routing, tools, limits, budgets, compaction, hallucination, Guardian, visibility", "Part 3, Steps 3.3-3.10"],
    ["6", "Paste the app keys and test the connection", "Part 3, Step 3.11 (Quilr Connect)"],
    ["7", "Run routing and tool control missions", "LAB-01 to LAB-03"],
    ["8", "Run limit, budget and compaction missions", "LAB-04 to LAB-06"],
    ["9", "Run hallucination and Guardian missions", "LAB-07, LAB-08 (protect app)"],
    ["10", "Run model visibility missions", "LAB-09"],
    ["11", "Run variants one at a time, reverting each change", "Lab views"],
    ["12", "Run and export the full suite", "Test Suite"],
], [14, 86, 74])
info("Gateway Labs is a test aid. Expected outcomes follow the Quilr AI documentation. The inferred pipeline is "
     "reconstructed from responses and model taps, so treat Quilr AI's own logs as the authoritative record.")


# ------------------------------------------------------------------ render
def render_pdf():
    pdf = T.QuilrPDF()
    T.build_cover(pdf)
    T.build_toc(pdf, TOC)
    pdf.add_page()
    for op in C:
        k = op[0]
        if k == "h":
            pdf.section_title(a(op[1]))
        elif k == "sub":
            pdf.sub_title(a(op[1]))
        elif k == "p":
            pdf.body(a(op[1]))
        elif k == "b":
            pdf.bullet(a(op[1]))
        elif k == "n":
            pdf.numbered(op[1], a(op[2]))
        elif k == "info":
            pdf.info_box(a(op[1]))
        elif k == "code":
            pdf.code_block(a(op[1]))
        elif k == "table":
            pdf.table([a(x) for x in op[1]], [[a(c) for c in r] for r in op[2]], op[3])
        elif k == "img":
            pdf.screenshot(os.path.join(HERE, op[1]), a(op[2]))
    out = os.path.join(HERE, T.OUTPUT_FILENAME)
    pdf.output(out)
    return out


def md_cell(s):
    return str(s).replace("|", "\\|")


def render_md():
    L = ["![Quilr AI](QuilrIcons/logo_128x128.png)", "", f"# {T.DOCUMENT_TITLE}", f"### {T.DOCUMENT_SUBTITLE}", "",
         f"**Quilr AI | Adapt AI Securely** - Version {T.VERSION}", "", "## Table of Contents", ""]
    L += [f"- {t.strip()}" for t in TOC] + [""]
    for op in C:
        k = op[0]
        if k == "h":
            L += ["", f"## {op[1]}", ""]
        elif k == "sub":
            L += ["", f"### {op[1]}", ""]
        elif k == "p":
            if L and L[-1][:1] in "-0123456789" and L[-1][:2] != "--":
                L.append("")
            L += [op[1], ""]
        elif k == "b":
            L.append(f"- {op[1]}")
        elif k == "n":
            L.append(f"{op[1]}. {op[2]}")
        elif k == "info":
            L += ["", f"> **Note:** {op[1]}", ""]
        elif k == "code":
            L += ["", "```", op[1], "```", ""]
        elif k == "table":
            L += ["", "| " + " | ".join(op[1]) + " |", "|" + "---|" * len(op[1])]
            L += ["| " + " | ".join(md_cell(c) for c in r) + " |" for r in op[2]]
            L.append("")
        elif k == "img":
            L += ["", f"![{op[2]}]({op[1]})", f"*{op[2]}*", ""]
    L += ["", "---", "*Quilr AI | Adapt AI Securely*", ""]
    out = os.path.join(HERE, MD_FILENAME)
    with open(out, "w") as f:
        f.write("\n".join(L))
    return out


def gh_anchor(t):
    import re
    t = t.strip().lower()
    t = re.sub(r"[^\w\- ]", "", t)
    return t.replace(" ", "-")


def render_readme():
    """README.md for GitHub: the full lab guide plus a quick start and the repository layout."""
    L = ['<p align="center"><img src="docs/QuilrIcons/logo_128x128.png" width="96" alt="Quilr AI"></p>', "",
         '<h1 align="center">Gateway Labs</h1>',
         '<p align="center"><b>A portable test lab for the Quilr AI LLM Gateway</b><br>'
         '<i>Quilr AI | Adapt AI Securely</i></p>', "",
         f"Gateway Labs runs {len(SCENARIOS)} test missions ({N_BASE} baseline + {N_VAR} variants) against **your own "
         "[Quilr AI LLM Gateway](https://docs.quilrai.dev/llm-gateway) tenant** and scores every response against the "
         "documented behaviour. It covers topic and alias routing, tool control, token limits, per-agent caps, "
         "conversation compaction, hallucination detection, the Guardian agent and model visibility.", "",
         "Everything runs in Docker on macOS, Linux or Windows. The lab model nodes are published to Quilr AI through "
         "Cloudflare quick tunnels, so you don't need inbound ports, a public IP or anything installed on the host "
         "besides Docker.", "",
         '<p align="center"><img src="docs/shot-home.png" width="860" alt="Mission Control"></p>', "",
         "## Quick start", "",
         "```bash",
         f"git clone {REPO_URL}.git",
         "cd gateway-labs",
         "./lab.sh doctor      # check Docker, ports and network",
         "./lab.sh up          # generate secrets, build, start, print tunnel URLs + provider info",
         "```", "",
         "Windows PowerShell: `.\\lab.ps1 doctor` and `.\\lab.ps1 up` (if scripts are blocked: "
         "`powershell -ExecutionPolicy Bypass -File .\\lab.ps1 up`).", "",
         "Then open http://localhost:8080, enter the access code printed by `up`, and follow "
         "[Part 3](#" + gh_anchor("5. Part 3 - Configure the Quilr AI Platform (Step by Step)") + ") to configure Quilr AI. "
         "A printable copy of this guide is in [docs/Quilr-AI-Gateway-Labs-Lab-Guide.pdf](docs/Quilr-AI-Gateway-Labs-Lab-Guide.pdf).", "",
         "## Repository layout", "",
         "| Path | Contents |", "|---|---|",
         "| `lab.sh` / `lab.ps1` | Helper for bash (macOS, Linux, WSL, Git Bash) and PowerShell (Windows) |",
         "| `docker-compose.yml` | Model nodes, agent, frontend, Cloudflare tunnels, self-test simulator (profile `selftest`) |",
         "| `.env.example` | Template for `.env` (secrets and ports); `.env` is generated on first run and git-ignored |",
         "| `services/model/` | Deterministic mock model nodes (OpenAI-compatible) with model taps and chaos control |",
         "| `services/agent/` | Test-runner agent, missions (`scenarios.py`), Quilr AI baseline (`quilr_baseline.json`), linter, self-test |",
         "| `services/frontend/` | Web UI (nginx + vanilla JS) |",
         "| `services/gateway/` | Gateway simulator used only by `./lab.sh selftest` |",
         "| `docs/` | Lab guide (PDF + Markdown), its generator and screenshots |", "",
         "## Contents", ""]
    for t in TOC:
        title = t.split(None, 1)[1] if t[0].isdigit() else t
        full = next(op[1] for op in C if op[0] == "h" and op[1].startswith(t.split()[0]))
        L.append(f"- [{t.strip()}](#{gh_anchor(full)})")
    L.append("")
    for op in C:
        k = op[0]
        if k == "h":
            L += ["", f"## {op[1]}", ""]
        elif k == "sub":
            L += ["", f"### {op[1]}", ""]
        elif k == "p":
            if L and L[-1][:1] in "-0123456789" and L[-1][:2] != "--":
                L.append("")
            L += [op[1], ""]
        elif k == "b":
            L.append(f"- {op[1]}")
        elif k == "n":
            L.append(f"{op[1]}. {op[2]}")
        elif k == "info":
            L += ["", "> [!NOTE]", f"> {op[1]}", ""]
        elif k == "code":
            L += ["", "```", op[1], "```", ""]
        elif k == "table":
            L += ["", "| " + " | ".join(op[1]) + " |", "|" + "---|" * len(op[1])]
            L += ["| " + " | ".join(md_cell(c) for c in r) + " |" for r in op[2]]
            L.append("")
        elif k == "img":
            L += ["", f'<p align="center"><img src="docs/{op[1]}" width="860" alt="{op[2].split(" - ")[0]}"><br>'
                  f"<i>{op[2]}</i></p>", ""]
    L += ["", "## Rebuilding this guide", "",
          "`README.md`, `docs/Quilr-AI-Gateway-Labs-Lab-Guide.md` and the PDF are generated from "
          "`docs/build_lab_guide.py`, and the mission tables come straight from `services/agent/scenarios.py`. "
          "After changing either file, run `./lab.sh guide` (or `.\\lab.ps1 guide`). It builds inside a container, "
          "so no local Python is needed.", "",
          "---", "*Quilr AI | Adapt AI Securely*", ""]
    out = os.path.join(HERE, "..", "README.md")
    import re
    txt = re.sub(r"\n{3,}", "\n\n", "\n".join(L))
    with open(out, "w") as f:
        f.write(txt)
    return os.path.normpath(out)


if __name__ == "__main__":
    print("README:", render_readme())
    print("Markdown:", render_md())
    print("PDF:", render_pdf())
