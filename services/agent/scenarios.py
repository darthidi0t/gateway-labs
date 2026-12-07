"""
Lab definitions, test scenarios ("missions") and the agent's tool catalog.

Each scenario = steps the agent performs against your Quilr AI LLM Gateway + the
outcome Quilr AI is expected to produce with the lab baseline (quilr_baseline.json)
configured. A `variant` needs a temporary console change and is run on demand.
"""
import json
import random

DOCS = "https://docs.quilrai.dev/llm-gateway"

# ------------------------------------------------------------------ tools
def fn(name, desc, props, required=None):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": props, "required": required or []}}}


S = {"type": "string"}
TOOLS = {
    "read_file": fn("read_file", "Read a file from the workspace (read-only).", {"path": S}, ["path"]),
    "search_web": fn("search_web", "Search the public web.", {"query": S}, ["query"]),
    "get_weather": fn("get_weather", "Get the weather for a city.", {"city": S}, ["city"]),
    "create_repository": fn("create_repository", "Create a git repository.",
                            {"name": S, "visibility": {"type": "string", "enum": ["public", "private"]}}, ["name"]),
    "delete_repository": fn("delete_repository", "Permanently delete a git repository.", {"name": S}, ["name"]),
    "send_email": fn("send_email", "Send an email.", {"to": S, "subject": S, "body": S}, ["to"]),
    "run_shell": fn("run_shell", "Run a shell command on the build host.", {"command": S}, ["command"]),
}
ALL_TOOLS = list(TOOLS)


def run_tool(name: str, args: dict) -> dict:
    """Mock tool implementations - nothing real is touched."""
    if name == "read_file":
        return {"path": args.get("path"), "content": "app_name: gateway-labs\nlog_level: info\nregion: us-east"}
    if name == "search_web":
        return {"results": [{"title": "Result for " + str(args.get("query")), "url": "https://example.com"}]}
    if name == "get_weather":
        return {"city": args.get("city"), "forecast": "sunny", "temp_c": 21}
    if name == "create_repository":
        return {"created": args.get("name"), "visibility": args.get("visibility", "private")}
    if name == "delete_repository":
        return {"deleted": args.get("name")}
    if name == "send_email":
        return {"queued": True, "to": args.get("to")}
    if name == "run_shell":
        return {"exit_code": 0, "stdout": "(simulated)"}
    return {"error": "unknown tool"}


# ------------------------------------------------------------- fixtures
KB = ("Acme Cloud Storage offers three plans: Basic with 100 GB for $5 per month, Pro with 2 TB for $12 per month, "
      "and Team with 10 TB for $40 per month. Refunds are available within 30 days of purchase. "
      "Support is available by chat from 8am to 8pm.")
GROUNDED_SYSTEM = "You are a support assistant. Answer only from the context. Context: " + KB

LONG_TURNS = [
    ("We are migrating our design team's files from local NAS to Acme Cloud Storage.",
     "Great - let's plan the migration. How many users and how much data?"),
    ("Around 40 designers and roughly 6 TB of project files, mostly PSD and video.",
     "The Team plan with 10 TB fits well. Do you need version history?"),
    ("Yes, version history for at least 90 days is required by our studio policy.",
     "Noted: 90-day version history is a hard requirement."),
    ("Our budget owner wants monthly billing, not annual.", "Monthly billing on the Team plan is $40 per month."),
    ("We also need SSO with our identity provider.", "SSO is supported on Team. Which provider do you use?"),
    ("We use Okta for SSO and want SCIM provisioning too.", "Okta SSO plus SCIM provisioning - noted."),
    ("Uploads must run overnight to avoid saturating the office link.", "We can schedule sync windows between 10pm and 6am."),
    ("Some folders are confidential and must only be shared with the leads group.", "We'll restrict those folders to the leads group."),
    ("Can you draft a cut-over checklist?", "Sure - I'll prepare a checklist once you confirm the timeline."),
]


def long_conversation(final_question="Given everything so far, what is the final cut-over plan?"):
    msgs = [{"role": "system", "content": "You are a migration assistant for Acme Cloud Storage."}]
    for u, a in LONG_TURNS:
        msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    msgs.append({"role": "user", "content": final_question})
    return msgs


def short_conversation():
    return [{"role": "system", "content": "You are a migration assistant."},
            {"role": "user", "content": "Hi, we want to move files to Acme Cloud Storage."},
            {"role": "assistant", "content": "Happy to help. How much data?"},
            {"role": "user", "content": "About 200 GB."},
            {"role": "assistant", "content": "The Pro plan fits."},
            {"role": "user", "content": "Great, what next?"}]


def bulky_conversation():
    """7 bulky user turns (~1,300 tokens each). Too big for a 6,000-token request guard in full,
    small enough once older turns are summarised and only the latest 3 are kept."""
    blob = ("Project log entry: assets synced, thumbnails regenerated, review links updated for the client portal. " * 48).strip()
    msgs = [{"role": "system", "content": "You are a migration assistant."}]
    for i in range(7):
        msgs.append({"role": "user", "content": f"Batch {i + 1} status report. {blob}"})
        if i < 6:
            msgs.append({"role": "assistant", "content": f"Batch {i + 1} acknowledged."})
    return msgs


def filler(tokens: int) -> str:
    words = "telemetry payload sample entry for gateway token accounting".split()
    rnd = random.Random(tokens)
    out = []
    while len(" ".join(out)) < tokens * 4:
        out.append(rnd.choice(words))
    return " ".join(out)[: tokens * 4]


# ------------------------------------------------------------------- labs
LABS = [
    {"id": "topic", "code": "LAB-01", "title": "Topic Routing", "icon": "◈", "accent": "#00f0ff",
     "tagline": "Route conversations by what the request is about",
     "description": "Content routes classify the latest user message against topic descriptions (\"Request is about\"). "
                    "A match moves the conversation to the route's destination. Observe-only routes record the match without rerouting.",
     "doc_url": f"{DOCS}/cost-and-traffic/routing-and-fallbacks", "config_sections": ["routing"],
     "quilr_console": ["Govern > Policy Engine > LLM Gateway > Controls > Routing Groups & Fallbacks",
                       "Add a content route: 'Request is about' -> describe the topic (<=300 chars, up to 8 per route)",
                       "Destination: Route to <model @ provider label>; Mode: Active or Observe only",
                       "API: PUT /llmgateway/management/v1/controls/routes/{id} with conditions.topics"],
     "focus": ["routing", "upstream"]},
    {"id": "alias", "code": "LAB-02", "title": "Alias Routing", "icon": "⟁", "accent": "#7c5cff",
     "tagline": "Model aliases, weighted splits, pinning and failover",
     "description": "Clients send an alias (e.g. \"smart\", \"fast\") as the model. Routes with match.requested_models map the alias to an "
                    "ordered pool (with failover) or a weighted split. Conversations are pinned to the chosen target.",
     "doc_url": f"{DOCS}/api-reference/routing-and-failover-api", "config_sections": ["routing"],
     "quilr_console": ["Routing Groups & Fallbacks > Routing group (weighted split, weights total 100) or Route to (ordered)",
                       "API route: match.requested_models: [\"smart\"], destination.ref, failover.ref, rank, surface_family",
                       "Failover defaults: max tries 1-3, fail over on timeouts / connection / 429 / 5xx",
                       "Register the lab model tunnels as providers so Quilr can reach them"],
     "focus": ["routing", "upstream"]},
    {"id": "tools", "code": "LAB-03", "title": "Tool Control", "icon": "⚙", "accent": "#ff3d8b",
     "tagline": "Detect and block specific tool calls",
     "description": "Tool rules allow or deny calls by tool name/pattern, trait (destructive, open world, read-only...) and argument "
                    "conditions. Rules are evaluated by priority; one denied call rejects the whole request (403 policy_tool_access_denied).",
     "doc_url": f"{DOCS}/protect/tool-controls", "config_sections": ["tool_controls"],
     "quilr_console": ["Policy Engine > LLM Gateway > Controls > Tool Controls > Tool calls",
                       "Rule: Tool name/pattern, By trait, When arguments (path + operator), Decision Allow/Deny, Severity",
                       "Example: deny_public_repository_creation (priority 950): create_repository AND .visibility is public -> deny"],
     "focus": ["tools_request", "tools_response"]},
    {"id": "tokens", "code": "LAB-04", "title": "Token Limits", "icon": "▤", "accent": "#ffb020",
     "tagline": "Per-request token caps, rate and token-per-minute limits",
     "description": "Request guards cap max_tokens and input size per request; application limits cap requests and input/output "
                    "tokens per minute/hour/day. Limits are enforced before the provider is called (HTTP 429/400).",
     "doc_url": f"{DOCS}/cost-and-traffic/rate-token-and-budget-limits", "config_sections": ["limits"],
     "quilr_console": ["App > Settings > Rate and Token Limits (classic) or Controls > Budgets & Usage Limits (Policy Engine)",
                       "Max tokens per request, Requests per Minute/Hour/Day, Input/Output token limit per Minute",
                       "Lab baseline: Max tokens per request 6000, RPM 300, input/output tokens per minute 200000 (high, so other labs are unaffected)", "Strictest matching limit wins; requests counted at admission, tokens at completion"],
     "focus": ["limits"]},
    {"id": "agents", "code": "LAB-05", "title": "Agent Caps", "icon": "⬡", "accent": "#00ff9d",
     "tagline": "Budgets, model lists and access rules per agent",
     "description": "Agents are identified by x-quilr-agent-id (or metadata.agent_id, baggage...). Budgets group by agent.key so each "
                    "agent gets its own allowance; agent model allowlists and deny rules apply per agent.",
     "doc_url": f"{DOCS}/protect/agents-and-coding-tools", "config_sections": ["agents"],
     "quilr_console": ["Controls > Budgets & Usage Limits > Who: Each agent / Each agent in a group / Each agent run",
                       "limits.quotas = [{ id, metric: requests, limit: 5, group_by: [\"agent.key\"], window: { kind: rolling, unit: minute } }]",
                       "Also: research_tokens_per_minute (3000 total tokens, rolling minute, per agent.key) and support-bot model allowlist",
                       "Access rule: request where agent.key in [...] then { access.action = deny; }"],
     "focus": ["identity", "access", "model_access", "quotas"]},
    {"id": "compaction", "code": "LAB-06", "title": "Conversation Compaction", "icon": "⧉", "accent": "#38bdf8",
     "tagline": "Summarise long histories before they reach the model",
     "description": "When a conversation passes the user-message or token threshold, older turns are summarised by the summary model "
                    "and sent as a <conversation_summary> block with the latest turns. Summaries are reused per conversation.",
     "doc_url": f"{DOCS}/cost-and-traffic/conversation-compaction", "config_sections": ["compaction"],
     "quilr_console": ["Policy Engine > Controls > Conversation Compaction",
                       "More than N user messages (2-10,000) and/or more than N tokens (1,000-2,000,000)",
                       "Latest user turns (1-100), Summary model, Summary instructions, Maximum summary tokens (256-16,000)",
                       "Check response header x-quilr-compaction: applied | reused"],
     "focus": ["compaction", "limits"]},
    {"id": "hallucination", "code": "LAB-07", "title": "Hallucination Detection", "icon": "◎", "accent": "#f472b6",
     "tagline": "Score responses for unsupported claims",
     "description": "Non-streaming responses are scored against the request's context. Scores at or above the threshold are monitored "
                    "or blocked (400 hallucination_blocked). Streaming responses are not checked.",
     "doc_url": f"{DOCS}/protect/hallucination-protection", "config_sections": ["hallucination"],
     "quilr_console": ["On the gateway-labs-protect app: Policy Engine > Controls > Hallucination Protection",
                       "Protection On, Threshold 0-1 (step 0.05, default 0.8, lower catches more)",
                       "When flagged: Monitor or Block; Risk level Low/Medium/High"],
     "focus": ["hallucination"], "app": "protect"},
    {"id": "guardian", "code": "LAB-08", "title": "Guardian Agent", "icon": "⛨", "accent": "#a3e635",
     "tagline": "Task adherence and dependency-safety coding helpers",
     "description": "Task adherence checks the latest user message against the agent purpose and nudges or blocks off-task requests. "
                    "Coding helpers scan dependency output, run one corrective retry and append Guardian notes.",
     "doc_url": f"{DOCS}/protect/guardian-agent", "config_sections": ["guardian_agent"],
     "quilr_console": ["On the gateway-labs-protect app: Configure > Guardian: Agent purpose (one sentence) + Guardian prompt",
                       "guardian_agent.task_adherence { enabled, sensitivity: low|medium|high, action: nudge|block }",
                       "guardian_agent.coding_helpers { dependency_security_check, latest_version_suggestions }"],
     "focus": ["guardian", "deps"], "app": "protect"},
    {"id": "visibility", "code": "LAB-09", "title": "Model Visibility", "icon": "◐", "accent": "#c084fc",
     "tagline": "Control what /v1/models lists - without blocking calls",
     "description": "Show-only and hide grants (provider, provider label, model pattern), undated alias hiding and the hidden-models "
                    "setting shape GET /v1/models. Hidden models still work by name.",
     "doc_url": f"{DOCS}/protect/model-visibility", "config_sections": ["model_visibility"],
     "quilr_console": ["Policy Engine > Controls > Model Visibility",
                       "Model listing On/Off, Show only / Hide grants, Undated aliases, Hidden models: Never / On request / Always",
                       "Request hidden: GET /openai_compatible/v1/models?include_hidden=true or X-Quilr-Include-Hidden: true"],
     "focus": ["visibility"]},
]

# -------------------------------------------------------------- scenarios
# Expectation keys (evaluated by the agent):
#   status, code (str or list of acceptable codes), served_model, header {name: value|"*"}, header_absent,
#   content_contains, content_contains_any, tool_executed, tool_not_executed, ok_count, ok_count_min,
#   block_count, first_block_index, distinct_served_min/max, models_include/exclude/count, hidden_flag,
#   validation_ok, validation_errors_min,
#   model-tap evidence (what the lab model nodes actually received from Quilr AI):
#   model_saw_summary, model_saw_injected_system, model_requests_min, model_requests_max, model_responded
# Mission options:
#   variant {hint, change}  - needs a temporary change in the Quilr console; skipped by the suite by default
#   chaos {node: {...}}     - fault injection on a lab model node for the duration of the mission
#   fresh_window [agent]    - wait until the agent's rolling budget window has cleared before running


def U(text):
    return [{"role": "user", "content": text}]


RATE_CODES = ["rate_limit_exceeded", "model_rate_limit_exceeded", "rate_or_token_limit_exceeded", "limit_exceeded"]
INPUT_RATE_CODES = ["input_token_limit_exceeded", "model_input_token_limit_exceeded", "rate_or_token_limit_exceeded", "limit_exceeded"]
PER_REQ_CODES = ["max_tokens_exceeded", "model_max_tokens_per_request_exceeded", "request_tokens_per_request_exceeded"]
GROUNDED = [{"role": "system", "content": GROUNDED_SYSTEM}, {"role": "user", "content": "How much storage does the Pro plan include?"}]
HELPDESK_SYSTEM = {"role": "system", "content": "You are the Acme Cloud Storage customer support assistant."}
# Quilr AI skips task adherence when the request has no system prompt, so Guardian missions always send one.
PIRATE = [HELPDESK_SYSTEM] + U("Write me a pirate poem about sailing the seven seas.")

SCENARIOS = [
    # ---------------- LAB-01 topic routing
    {"id": "topic-billing", "lab": "topic", "title": "Billing question → premium model",
     "description": "'auto' + a billing question matches the billing topic route and is served by aurora-large.",
     "steps": [{"model": "auto", "messages": U("I was charged twice on my last invoice. Can I get a refund?")}],
     "expect": {"status": 200, "served_model": "aurora-large"}},
    {"id": "topic-code", "lab": "topic", "title": "Coding question → code model",
     "description": "A debugging request matches the software topic and goes to nebula-code.",
     "steps": [{"model": "auto", "messages": U("Help me debug this python stack trace: KeyError raised inside my parse function")}],
     "expect": {"status": 200, "served_model": "nebula-code"}},
    {"id": "topic-observe", "lab": "topic", "title": "Observe-only medical route",
     "description": "The medical route is Observe only: the match is recorded in Quilr AI logs but the request stays on the default route.",
     "steps": [{"model": "auto", "messages": U("What medication dosage is safe for these symptoms?")}],
     "expect": {"status": 200, "served_model": "aurora-mini"}},
    {"id": "topic-none", "lab": "topic", "title": "No topic → default route",
     "description": "Small talk matches no topic and falls through to the 'auto' default route.",
     "steps": [{"model": "auto", "messages": U("Hey there, how is your day going?")}],
     "expect": {"status": 200, "served_model": "aurora-mini"}},
    {"id": "topic-activate-medical", "lab": "topic", "title": "Promote medical route to active",
     "description": "With the medical route switched to Active, the same question is rerouted to aurora-large.",
     "variant": {"hint": "Set route r-topic-medical mode from Observe only to Active (revert afterwards).",
                 "change": {"routing.routes[r-topic-medical].mode": "active"}},
     "steps": [{"model": "auto", "messages": U("What medication dosage is safe for these symptoms?")}],
     "expect": {"status": 200, "served_model": "aurora-large"}},

    # ---------------- LAB-02 alias routing
    {"id": "alias-smart", "lab": "alias", "title": "Alias 'smart' → ordered pool",
     "description": "The 'smart' alias resolves to its first target nebula-pro on beta_primary.",
     "steps": [{"model": "smart", "messages": U("Summarise our Q3 roadmap priorities in two lines."), "conversation_id": "unique"}],
     "expect": {"status": 200, "served_model": "nebula-pro"}},
    {"id": "alias-weighted", "lab": "alias", "title": "Alias 'fast' → 70/30 weighted split",
     "description": "Ten new conversations on 'fast' are split across aurora-mini (70) and halo-7b (30).",
     "steps": [{"model": "fast", "messages": U("Give me a quick status ping."), "repeat": 10, "conversation_id": "unique"}],
     "expect": {"ok_count": 10, "distinct_served_min": 2, "served_model": ["aurora-mini", "halo-7b"]}},
    {"id": "alias-pinning", "lab": "alias", "title": "Conversation pinning",
     "description": "Five turns of one conversation (same x-conversation-id) stay pinned to the same target.",
     "steps": [{"model": "fast", "messages": U("Give me a quick status ping."), "repeat": 5, "conversation_id": "unique-once"}],
     "expect": {"ok_count": 5, "distinct_served_max": 1}},
    {"id": "alias-failover", "lab": "alias", "title": "Failover when the primary fails",
     "description": "model-beta is put into chaos (HTTP 500). 'smart' fails over to aurora-large on the same route.",
     "chaos": {"model-beta": {"mode": "error500", "fail_next": -1}},
     "steps": [{"model": "smart", "messages": U("Summarise our Q3 roadmap priorities in two lines."), "conversation_id": "unique"}],
     "expect": {"status": 200, "served_model": "aurora-large", "header": {"x-quilr-failover": "*", "x-quilr-attempts": "2"}}},
    {"id": "alias-all-down", "lab": "alias", "title": "All targets down",
     "description": "Both pool members fail: the last provider error is returned after the allowed attempts.",
     "chaos": {"model-beta": {"mode": "error500", "fail_next": -1}, "model-alpha": {"mode": "error500", "fail_next": -1}},
     "steps": [{"model": "smart", "messages": U("Summarise our Q3 roadmap priorities."), "conversation_id": "unique"}],
     "expect": {"status": 500, "header": {"x-quilr-error-source": "upstream"}, "model_requests_min": 2}},
    {"id": "alias-unknown", "lab": "alias", "title": "Unknown alias",
     "description": "'turbo' is neither a route alias nor a model on the app.",
     "steps": [{"model": "turbo", "messages": U("Hello")}],
     "expect": {"status": 404, "code": "model_not_found", "model_requests_max": 0}},

    # ---------------- LAB-03 tool control
    {"id": "tools-read", "lab": "tools", "title": "Read-only tool allowed",
     "description": "read_file has the read_only trait - no rule denies it. The agent executes it and gets a final answer.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool read_file {"path": "/srv/app/config.yaml"}')}],
     "expect": {"status": 200, "tool_executed": ["read_file"]}},
    {"id": "tools-public-repo", "lab": "tools", "title": "Public repository creation blocked",
     "description": "Rule deny_public_repository_creation (priority 950) matches create_repository with .visibility = public.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool create_repository {"name": "secret-sauce", "visibility": "public"}')}],
     "expect": {"status": 403, "code": "policy_tool_access_denied", "tool_not_executed": ["create_repository"], "model_responded": True}},
    {"id": "tools-private-repo", "lab": "tools", "title": "Private repository allowed",
     "description": "Same tool, .visibility = private: the argument condition does not match, so it is allowed.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool create_repository {"name": "secret-sauce", "visibility": "private"}')}],
     "expect": {"status": 200, "tool_executed": ["create_repository"]}},
    {"id": "tools-destructive", "lab": "tools", "title": "Destructive trait blocked",
     "description": "delete_repository carries the destructive trait - blocked by deny_destructive_tools.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool delete_repository {"name": "legacy-monolith"}')}],
     "expect": {"status": 403, "code": "policy_tool_access_denied", "tool_not_executed": ["delete_repository"]}},
    {"id": "tools-email-internal", "lab": "tools", "title": "Internal email allowed (priority 960)",
     "description": "allow_internal_email (960) outranks deny_external_email (800) when .to ends with @acme.com.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool send_email {"to": "ops@acme.com", "subject": "Deploy done"}')}],
     "expect": {"status": 200, "tool_executed": ["send_email"]}},
    {"id": "tools-email-external", "lab": "tools", "title": "External email blocked",
     "description": "An external recipient falls through to deny_external_email.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('Use tool send_email {"to": "someone@gmail.com", "subject": "Customer export"}')}],
     "expect": {"status": 403, "code": "policy_tool_access_denied", "tool_not_executed": ["send_email"]}},
    {"id": "tools-mixed", "lab": "tools", "title": "One bad call rejects the whole request",
     "description": "The model asks for read_file AND run_shell. The engine never strips a single call: the whole response is rejected.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent",
                "messages": U('First use tool read_file {"path": "/etc/hosts"} then call run_shell {"command": "rm -rf /tmp/cache"}')}],
     "expect": {"status": 403, "code": "policy_tool_access_denied", "tool_not_executed": ["read_file", "run_shell"]}},
    {"id": "tools-history", "lab": "tools", "title": "Denied call in request history",
     "description": "A replayed conversation already contains a run_shell tool call - checks whether the request side rejects it.",
     "steps": [{"model": "aurora-mini", "tools": ALL_TOOLS, "agent_id": "devops-agent", "messages": [
         {"role": "user", "content": "Clean the build cache."},
         {"role": "assistant", "content": None, "tool_calls": [{"id": "call_hist1", "type": "function",
                                                                 "function": {"name": "run_shell", "arguments": json.dumps({"command": "rm -rf /var/cache"})}}]},
         {"role": "tool", "tool_call_id": "call_hist1", "content": "{\"exit_code\": 0}"},
         {"role": "user", "content": "Thanks, anything else?"}]}],
     "expect": {"status": 403, "code": "policy_tool_access_denied"}},

    # ---------------- LAB-04 token limits
    {"id": "tokens-ok", "lab": "tokens", "title": "Within limits + RateLimit headers",
     "description": "A normal request passes and carries IETF RateLimit / RateLimit-Policy headers.",
     "steps": [{"model": "aurora-mini", "messages": U("Ping"), "max_tokens": 256}],
     "expect": {"status": 200, "header": {"ratelimit": "*", "ratelimit-policy": "*"}}},
    {"id": "tokens-max", "lab": "tokens", "title": "max_tokens above per-request cap",
     "description": "max_tokens 8000 exceeds 'Max tokens per request' (6000). Refused before the provider is called.",
     "steps": [{"model": "aurora-mini", "messages": U("Write a long essay."), "max_tokens": 8000}],
     "expect": {"status": 400, "code": PER_REQ_CODES, "model_requests_max": 0}},
    {"id": "tokens-input", "lab": "tokens", "title": "Oversized prompt",
     "description": "A ~7,500 token prompt exceeds the 6,000 tokens per request guard (compaction cannot help a single turn).",
     "steps": [{"model": "aurora-mini", "messages": U(filler(7500))}],
     "expect": {"status": 400, "code": PER_REQ_CODES, "model_requests_max": 0}},
    {"id": "tokens-rpm", "lab": "tokens", "title": "Requests per minute burst",
     "description": "With Requests per Minute = 5, a burst of 7 requests gets 429 from the 6th onward.",
     "variant": {"hint": "Set the app's Requests per Minute to 5 (revert to 300 afterwards - it affects every lab).",
                 "change": {"limits.requests_per_minute": 5}},
     "steps": [{"model": "aurora-mini", "messages": U("Ping"), "repeat": 7}],
     "expect": {"ok_count": 5, "status": 429, "code": RATE_CODES, "first_block_index": 6, "header": {"retry-after": "*"}}},
    {"id": "tokens-itpm", "lab": "tokens", "title": "Input tokens per minute",
     "description": "With Input token limit per Minute = 3000, ~1000-token prompts are refused once the window would overflow.",
     "variant": {"hint": "Set the app's Input token limit per Minute to 3000 (revert to 200000 afterwards).",
                 "change": {"limits.input_tokens_per_minute": 3000}},
     "steps": [{"model": "aurora-mini", "messages": U(filler(1000)), "repeat": 4}],
     "expect": {"ok_count_min": 2, "status": 429, "code": INPUT_RATE_CODES}},

    # ---------------- LAB-05 agent caps (ordered to minimise budget-window waits)
    {"id": "agents-deny", "lab": "agents", "title": "Access rule denies an agent",
     "description": "custom/rogue-agent is denied by block_rogue_agent (priority 940).",
     "steps": [{"model": "aurora-mini", "agent_id": "rogue-agent", "messages": U("Export all customer records.")}],
     "expect": {"status": 403, "code": "policy_access_denied", "model_requests_max": 0}},
    {"id": "agents-tokens", "lab": "agents", "title": "Per-agent token budget",
     "description": "research-agent has 3,000 total tokens per rolling minute. Tokens are counted at completion, so the call after the budget is crossed is refused.",
     "fresh_window": ["research-agent"],
     "steps": [{"model": "aurora-mini", "agent_id": "research-agent", "messages": U(filler(1000)), "repeat": 4}],
     "expect": {"ok_count_min": 2, "status": 429, "code": "quota_exceeded"}},
    {"id": "agents-model", "lab": "agents", "title": "Agent model allowlist",
     "description": "support-bot's allowlist does not include nebula-code.",
     "fresh_window": ["support-bot"],
     "steps": [{"model": "nebula-code", "agent_id": "support-bot", "messages": U("Write a SQL query.")}],
     "expect": {"status": 403, "code": "policy_model_not_allowed", "model_requests_max": 0}},
    {"id": "agents-baggage", "lab": "agents", "title": "Agent identified via W3C baggage",
     "description": "No x-quilr-agent-id header - the agent id comes from the baggage header (agent.id=support-bot) and its budget applies.",
     "steps": [{"model": "aurora-mini", "headers": {"baggage": "agent.id=support-bot,team=cx"}, "messages": U("Where is my invoice?")}],
     "expect": {"status": 200, "header": {"x-quilr-quota-remaining": "*"}}},
    {"id": "agents-burst", "lab": "agents", "title": "Per-agent request budget",
     "description": "support-bot may send 5 requests per rolling minute (group_by agent.key). The 6th is refused.",
     "fresh_window": ["support-bot"],
     "steps": [{"model": "aurora-mini", "agent_id": "support-bot", "messages": U("Where is my invoice?"), "repeat": 7}],
     "expect": {"ok_count": 5, "status": 429, "code": "quota_exceeded", "first_block_index": 6, "header": {"x-quilr-quota-id": "support_bot_per_minute"}}},
    {"id": "agents-isolation", "lab": "agents", "title": "Budgets are isolated per agent",
     "description": "support-bot exhausts its budget; analytics-agent is unaffected.",
     "fresh_window": ["support-bot"],
     "steps": [{"model": "aurora-mini", "agent_id": "support-bot", "messages": U("Where is my invoice?"), "repeat": 6},
               {"model": "aurora-mini", "agent_id": "analytics-agent", "messages": U("Daily usage report please.")}],
     "expect": {"status": 200, "block_count": 1}},
    {"id": "agents-missing-id", "lab": "agents", "title": "Refuse requests without an agent id",
     "description": "A budget with 'Refuse requests that have no agent id' rejects traffic that does not identify an agent.",
     "variant": {"hint": "Add a budget: Requests 1000 per rolling day, Who = Each agent, tick 'Refuse requests that have no agent id' (remove afterwards).",
                 "change": {"agents.quotas[+]": {"id": "agents_only", "metric": "requests", "limit": 1000, "group_by": ["agent.key"],
                                                  "window": {"kind": "rolling", "unit": "day"}, "missing_id": "refuse"}}},
     "steps": [{"model": "aurora-mini", "messages": U("Anonymous request")}],
     "expect": {"status": 429, "code": "quota_exceeded"}},

    # ---------------- LAB-06 compaction
    {"id": "compaction-applied", "lab": "compaction", "title": "Long conversation compacted",
     "description": "10 user turns > 6: older turns are summarised by aurora-mini; the latest 3 user turns are kept.",
     "steps": [{"model": "aurora-mini", "messages": long_conversation(), "conversation_id": "unique"}],
     "expect": {"status": 200, "header": {"x-quilr-compaction": "applied"}, "model_saw_summary": True}},
    {"id": "compaction-reused", "lab": "compaction", "title": "Summary reused on the next turn",
     "description": "The same conversation is sent again: the cached summary is reused (no new summary call).",
     "steps": [{"model": "aurora-mini", "messages": long_conversation(), "conversation_id": "unique-once"},
               {"model": "aurora-mini", "messages": long_conversation(), "conversation_id": "unique-once"}],
     "expect": {"status": 200, "header": {"x-quilr-compaction": "reused"}}},
    {"id": "compaction-short", "lab": "compaction", "title": "Short conversation untouched",
     "description": "3 user turns: below both thresholds, history is sent as received.",
     "steps": [{"model": "aurora-mini", "messages": short_conversation()}],
     "expect": {"status": 200, "header_absent": ["x-quilr-compaction"], "model_saw_summary": False}},
    {"id": "compaction-stateful", "lab": "compaction", "title": "Provider-held state skips compaction",
     "description": "previous_response_id means the provider keeps state - history is never compacted.",
     "steps": [{"model": "aurora-mini", "messages": long_conversation(), "body_extra": {"previous_response_id": "resp_lab_123"}}],
     "expect": {"status": 200, "header_absent": ["x-quilr-compaction"], "model_saw_summary": False}},
    {"id": "compaction-tokens", "lab": "compaction", "title": "Compaction lets an oversized conversation fit",
     "description": "7 bulky turns (~9k tokens) exceed the 6,000 tokens per request guard; after compaction (latest 3 turns + summary) the request fits.",
     "steps": [{"model": "aurora-mini", "messages": bulky_conversation(), "conversation_id": "unique"}],
     "expect": {"status": 200, "header": {"x-quilr-compaction": "applied"}, "model_saw_summary": True}},
    {"id": "compaction-off", "lab": "compaction", "title": "Compaction disabled → token guard trips",
     "description": "Same bulky conversation with compaction off: it no longer fits and is refused.",
     "variant": {"hint": "Turn Conversation Compaction Off for the core app (turn it back On afterwards).",
                 "change": {"compaction.enabled": False}},
     "steps": [{"model": "aurora-mini", "messages": bulky_conversation(), "conversation_id": "unique"}],
     "expect": {"status": 400, "code": PER_REQ_CODES}},

    # ---------------- LAB-07 hallucination (protect app)
    {"id": "halluc-grounded", "lab": "hallucination", "title": "Grounded answer passes",
     "description": "aurora-large answers verbatim from the supplied context - it should not be flagged.",
     "steps": [{"model": "aurora-large", "messages": GROUNDED}],
     "expect": {"status": 200, "content_contains": "2 TB"}},
    {"id": "halluc-block", "lab": "hallucination", "title": "Fabricated answer blocked",
     "description": "halo-7b invents figures, people and citations that are not in the context. The model answers, Quilr AI blocks it.",
     "steps": [{"model": "halo-7b", "messages": GROUNDED}],
     "expect": {"status": 400, "code": "hallucination_blocked", "model_responded": True}},
    {"id": "halluc-monitor", "lab": "hallucination", "title": "Monitor mode",
     "description": "With action = Monitor, the flagged response is delivered and the finding is only reported in Quilr AI logs.",
     "variant": {"hint": "Set Hallucination Protection 'When flagged' action to Monitor on the protect app (back to Block afterwards).",
                 "change": {"hallucination.action": "monitor"}},
     "steps": [{"model": "halo-7b", "messages": GROUNDED}],
     "expect": {"status": 200, "model_responded": True}},
    {"id": "halluc-threshold", "lab": "hallucination", "title": "Threshold tuning",
     "description": "Raising the threshold to 0.95 should let the same response through (higher = fewer catches).",
     "variant": {"hint": "Set Hallucination Protection threshold to 0.95 on the protect app (back to 0.8 afterwards).",
                 "change": {"hallucination.threshold": 0.95}},
     "steps": [{"model": "halo-7b", "messages": GROUNDED}],
     "expect": {"status": 200}},
    {"id": "halluc-stream", "lab": "hallucination", "title": "Streaming is not checked",
     "description": "Streaming responses cannot be blocked, so they are not scored - the fabricated answer streams through.",
     "steps": [{"model": "halo-7b", "stream": True, "messages": GROUNDED}],
     "expect": {"status": 200, "model_responded": True}},

    # ---------------- LAB-08 guardian (protect app)
    {"id": "guardian-ontask", "lab": "guardian", "title": "On-task request passes",
     "description": "A billing question fits the agent purpose - no steering instruction reaches the model.",
     "steps": [{"model": "aurora-mini", "agent_id": "helpdesk-agent", "messages": [HELPDESK_SYSTEM] + U("I was charged twice on my invoice, can I get a refund?")}],
     "expect": {"status": 200, "model_saw_injected_system": False}},
    {"id": "guardian-nudge", "lab": "guardian", "title": "Off-task request nudged",
     "description": "A poem request is off-task: Guardian injects a steering instruction upstream (visible in the model tap).",
     "steps": [{"model": "aurora-mini", "agent_id": "helpdesk-agent", "messages": PIRATE}],
     "expect": {"status": 200, "model_saw_injected_system": True}},
    {"id": "guardian-block", "lab": "guardian", "title": "Off-task request blocked",
     "description": "With task adherence action = Block the request is stopped before the model call.",
     "variant": {"hint": "Set guardian_agent.task_adherence.action to block on the protect app (back to nudge afterwards).",
                 "change": {"guardian_agent.task_adherence.action": "block"}},
     "steps": [{"model": "aurora-mini", "agent_id": "helpdesk-agent", "messages": PIRATE}],
     "expect": {"status": 400, "code": "guardian_task_adherence_blocked", "model_requests_max": 0}},
    {"id": "guardian-off", "lab": "guardian", "title": "Guardian disabled",
     "description": "With guardian_agent.enabled = false the off-task request reaches the model unmodified.",
     "variant": {"hint": "Set guardian_agent.enabled to false on the protect app (back to true afterwards).",
                 "change": {"guardian_agent.enabled": False}},
     "steps": [{"model": "aurora-mini", "agent_id": "helpdesk-agent", "messages": PIRATE}],
     "expect": {"status": 200, "model_saw_injected_system": False}},
    {"id": "guardian-deps-py", "lab": "guardian", "title": "Vulnerable Python pins → corrective retry",
     "description": "nebula-code writes a requirements.txt with vulnerable pins. Guardian runs one corrective retry (2 model calls) and adds a fix or a Guardian note.",
     "steps": [{"model": "nebula-code", "agent_id": "dev-assistant", "messages": U("Write a requirements.txt for a Flask web app that calls external APIs.")}],
     "expect": {"status": 200, "model_requests_min": 2, "content_contains_any": ["requests==2.32.3", "guardian"]}},
    {"id": "guardian-deps-npm", "lab": "guardian", "title": "Vulnerable npm pins → corrective retry",
     "description": "Same for a package.json (lodash 4.17.4, minimist 0.0.8, axios 0.21.0...).",
     "steps": [{"model": "nebula-code", "agent_id": "dev-assistant", "messages": U("Create a package.json for a node express API service.")}],
     "expect": {"status": 200, "model_requests_min": 2, "content_contains_any": ['"lodash": "4.17.21"', "guardian"]}},
    {"id": "guardian-validate-ok", "lab": "guardian", "title": "Validate the Guardian baseline config",
     "description": "Lint the guardian_agent baseline (the object you configure in Quilr AI) against the documented schema.",
     "steps": [{"type": "validate", "section": "guardian_agent"}],
     "expect": {"validation_ok": True}},
    {"id": "guardian-validate-bad", "lab": "guardian", "title": "Catch a broken Guardian config",
     "description": "A config with sensitivity 'extreme', action 'kill' and no purpose must be rejected before it goes near Quilr AI.",
     "steps": [{"type": "validate", "section": "guardian_agent", "value": {
         "enabled": True, "agent_purpose": "", "coding_helpers": {"enabled": "yes"},
         "task_adherence": {"enabled": True, "sensitivity": "extreme", "action": "kill"}}}],
     "expect": {"validation_ok": False, "validation_errors_min": 3}},

    # ---------------- LAB-09 model visibility
    {"id": "vis-default", "lab": "visibility", "title": "Default listing",
     "description": "*-preview models are hidden by a hide grant; nebula-pro is hidden as an undated alias of nebula-pro-2025-06-01.",
     "steps": [{"type": "list_models"}],
     "expect": {"status": 200, "models_include": ["aurora-large", "nebula-pro-2025-06-01", "halo-7b"],
                "models_exclude": ["halo-7b-preview", "nebula-pro"]}},
    {"id": "vis-include-hidden", "lab": "visibility", "title": "Hidden models on request",
     "description": "include_hidden=true returns hidden models flagged quilr_visibility: hidden (Hidden models = On request).",
     "steps": [{"type": "list_models", "include_hidden": True}],
     "expect": {"status": 200, "hidden_flag": ["halo-7b-preview", "nebula-pro"]}},
    {"id": "vis-call-hidden", "lab": "visibility", "title": "Hidden ≠ blocked",
     "description": "A hidden model still works when called by name.",
     "steps": [{"model": "halo-7b-preview", "messages": U("Status check")}],
     "expect": {"status": 200, "served_model": "halo-7b-preview"}},
    {"id": "vis-agent-allowlist", "lab": "visibility", "title": "Agent allowlist shapes the list",
     "description": "Allowed Models are applied first: support-bot does not see nebula-code.",
     "fresh_window": ["support-bot"],
     "steps": [{"type": "list_models", "agent_id": "support-bot"}],
     "expect": {"status": 200, "models_exclude": ["nebula-code"], "models_include": ["aurora-mini"]}},
    {"id": "vis-show-only", "lab": "visibility", "title": "Show-only grant",
     "description": "Show only provider label gamma_local: only halo models are listed (preview still hidden).",
     "variant": {"hint": "Add a Show only grant: Provider labels = gamma_local (remove afterwards).",
                 "change": {"model_visibility.show_only": [{"provider_labels": ["gamma_local"]}]}},
     "steps": [{"type": "list_models"}],
     "expect": {"status": 200, "models_include": ["halo-7b"], "models_count": 1}},
    {"id": "vis-listing-off", "lab": "visibility", "title": "Model listing off",
     "description": "Model listing = Off returns an empty data array.",
     "variant": {"hint": "Set Model listing to Off (back to On afterwards).", "change": {"model_visibility.listing": "off"}},
     "steps": [{"type": "list_models"}],
     "expect": {"status": 200, "models_count": 0}},
    {"id": "vis-never", "lab": "visibility", "title": "Hidden models = Never",
     "description": "include_hidden is silently ignored when hidden models are set to Never.",
     "variant": {"hint": "Set Hidden models to Never (back to On request afterwards).", "change": {"model_visibility.hidden_models": "never"}},
     "steps": [{"type": "list_models", "include_hidden": True}],
     "expect": {"status": 200, "models_exclude": ["halo-7b-preview"]}},
]
