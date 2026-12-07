"""
Gateway Labs - test-runner agent for the Quilr AI LLM Gateway.

Sends every mission through YOUR Quilr AI LLM Gateway tenant (OpenAI-compatible
endpoint), runs a tool-calling loop with mock tools, and scores the outcome.

The gateway itself is a black box, so the agent reconstructs what happened from
  * the HTTP response (status, error.code, x-quilr-* / RateLimit headers), and
  * "model taps" - the lab's own model nodes record exactly what Quilr AI
    forwarded to them (compaction summaries, Guardian instructions, corrective
    retries, failover attempts, answers that Quilr AI later blocked).
"""
import asyncio
import copy
import json
import os
import re
import time
import uuid
from collections import deque

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import quilr_lint
from scenarios import LABS, SCENARIOS, TOOLS, run_tool

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "lab-admin")
ACCESS_CODE = os.getenv("LAB_ACCESS_CODE", "")
SETTINGS_PATH = os.getenv("SETTINGS_PATH", "/data/settings.json")
BASELINE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "quilr_baseline.json")


def parse_map(s):
    out = {}
    for part in (s or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


MODEL_NODES = parse_map(os.getenv("MODEL_NODES", "model-alpha=http://model-alpha:8000,model-beta=http://model-beta:8000,model-gamma=http://model-gamma:8000"))
TUNNELS = parse_map(os.getenv("TUNNELS", ""))
BASELINE = json.load(open(BASELINE_PATH))
NODE_LABEL = {p["node"]: p["label"] for p in BASELINE["providers"]}

settings = {
    "quilr_base_url": os.getenv("QUILR_BASE_URL", "https://guardrails.us.quilr.ai"),
    "quilr_api_key": os.getenv("QUILR_API_KEY", ""),
    "quilr_api_key_protect": os.getenv("QUILR_API_KEY_PROTECT", ""),
    "model_map": {},
    "setup_done": {},
}
try:
    with open(SETTINGS_PATH) as f:
        saved = json.load(f)
        settings.update({k: v for k, v in saved.items() if k in settings and (v or k not in ("quilr_api_key", "quilr_api_key_protect"))})
except Exception:
    pass


def save_settings():
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w") as f:
            json.dump(settings, f)
        os.chmod(SETTINGS_PATH, 0o600)
    except Exception:
        pass


app = FastAPI(title="Gateway Labs agent (Quilr AI target)")
client = httpx.AsyncClient(timeout=120)
ADMIN_H = {"X-Admin-Token": ADMIN_TOKEN}
RUN_LOCK = asyncio.Lock()
CALL_LOG = deque(maxlen=300)          # summaries for the traffic feed
CALLS_BY_ID: dict = {}                # full call records
LAST_AGENT_TS: dict = {}              # agent id -> last request time (budget windows)
PROBE_CACHE: dict = {}


@app.middleware("http")
async def access_guard(request: Request, call_next):
    path = request.url.path
    if ACCESS_CODE and path.startswith("/api/") and path not in ("/api/health", "/api/auth"):
        if request.headers.get("x-lab-access") != ACCESS_CODE:
            return JSONResponse({"error": "access code required"}, status_code=401)
    return await call_next(request)


def mask(k):
    return (k[:10] + "…" + k[-4:]) if k and len(k) > 16 else ("***" if k else None)


def app_key(app_name="core"):
    if app_name == "protect" and settings.get("quilr_api_key_protect"):
        return settings["quilr_api_key_protect"]
    return settings.get("quilr_api_key", "")


def base_url():
    return settings["quilr_base_url"].rstrip("/") + "/openai_compatible/v1"


def configured():
    return bool(settings.get("quilr_api_key"))


def map_model(m):
    return (settings.get("model_map") or {}).get(m, m)


def map_back(mid):
    inv = {v: k for k, v in (settings.get("model_map") or {}).items()}
    return inv.get(mid, mid)


def ctext(c):
    if c is None:
        return ""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join((p.get("text") or "") if isinstance(p, dict) else str(p) for p in c)
    return str(c)


def est_tokens(msgs):
    return sum(len(ctext(m.get("content"))) // 4 + 4 for m in msgs or [])


# =============================================================== model taps
async def tap_cursors():
    """Latest tap sequence number on every model node, taken just before a gateway call."""
    async def one(url):
        try:
            r = await client.get(url + "/admin/taps", params={"cursor": 1}, headers=ADMIN_H, timeout=5)
            return r.json().get("seq", -1)
        except Exception:
            return -1
    res = await asyncio.gather(*[one(u) for u in MODEL_NODES.values()])
    return dict(zip(MODEL_NODES.keys(), res))


async def fetch_taps(cursors):
    """Everything the model nodes received since the cursors - runs are serialised, so it belongs to this call."""
    async def one(node, url):
        if cursors.get(node, -1) < 0:
            return []
        try:
            r = await client.get(url + "/admin/taps", params={"after": cursors[node]}, headers=ADMIN_H, timeout=5)
            return [{**t, "node": node} for t in r.json()] if r.status_code == 200 else []
        except Exception:
            return []
    res = await asyncio.gather(*[one(n, u) for n, u in MODEL_NODES.items()])
    return sorted([t for lst in res for t in lst], key=lambda t: t["ts"])


def is_summary_tap(t):
    return ((t.get("response") or {}).get("content") or "").lstrip().startswith("Summary of earlier conversation")


def tap_evidence(taps, sent_messages):
    main = [t for t in taps if not is_summary_tap(t)]
    summ = [t for t in taps if is_summary_tap(t)]
    sent_sys = {ctext(m.get("content")).strip() for m in sent_messages or [] if m.get("role") in ("system", "developer")}
    injected = []
    for t in main:
        for m in t.get("messages") or []:
            c = (m.get("content") or "").strip()
            if m.get("role") in ("system", "developer") and c and c not in sent_sys and "<conversation_summary>" not in c:
                if c not in injected:
                    injected.append(c)
    saw_summary_block = any("<conversation_summary>" in (m.get("content") or "") for t in main for m in t.get("messages") or [])
    return {"main": main, "summary_taps": summ, "injected_system": injected,
            "saw_summary": bool(summ) or saw_summary_block, "responded": any(t.get("status") == 200 for t in main)}


# ========================================================== inferred trace
ORDER = ["auth", "identity", "access", "routing", "model_access", "limits", "quotas", "tools_request", "guardian",
         "compaction", "upstream", "tools_response", "deps", "hallucination", "accounting"]
CODE_STAGE = {
    "missing_api_key": "auth", "invalid_api_key": "auth", "expired_api_key": "auth", "jwt_auth_failed": "auth",
    "identity_required": "auth", "identity_check_failed": "auth",
    "policy_access_denied": "access", "source_ip_not_allowed": "access", "policy_source_ip_denied": "access",
    "model_not_found": "routing", "policy_routing_group_not_defined": "routing", "policy_routing_group_wrong_surface": "routing",
    "policy_provider_unsupported": "routing", "endpoint_not_enabled": "routing",
    "policy_model_not_allowed": "model_access", "model_access_denied": "model_access", "policy_model_denied": "model_access",
    "quota_exceeded": "quotas", "quota_price_unavailable": "quotas", "quota_usage_unavailable": "quotas", "quota_accounting_error": "quotas",
    "guardian_task_adherence_blocked": "guardian", "hallucination_blocked": "hallucination",
    "sensitive_data_blocked": "tools_request", "adversarial_content_blocked": "tools_request",
    "custom_intent_blocked": "tools_request", "language_blocked": "tools_request",
}


def stage_for_error(code, status, headers, ev):
    if code == "policy_tool_access_denied":
        return "tools_response" if any((t.get("response") or {}).get("tool_calls") for t in ev["main"]) else "tools_request"
    if code in CODE_STAGE:
        return CODE_STAGE[code]
    c = code or ""
    if any(k in c for k in ("rate_limit", "token_limit", "concurrency", "max_tokens", "tokens_per_request", "limit_exceeded", "request_tokens")):
        return "limits"
    if headers.get("x-quilr-error-source") == "upstream" or c.startswith("upstream") or c == "all_targets_unavailable" or status >= 500 or status == 0:
        return "upstream"
    return {401: "auth", 403: "access", 404: "routing", 429: "limits"}.get(status, "access")


def node_target(t):
    return {"model": t.get("model"), "provider_label": NODE_LABEL.get(t["node"], t["node"]), "node": t["node"]}


def infer_trace(call, sent_messages, taps, kind, app_name):
    st, h = call["status"], call["headers"]
    body = call["body"] if isinstance(call["body"], dict) else {}
    ev = tap_evidence(taps, sent_messages)
    req_h = call["request"]["headers"]
    stages = {}

    def add(stage, status, detail, data=None):
        stages[stage] = {"stage": stage, "status": status, "detail": detail, "data": data or {}, "t_ms": None}

    agent = req_h.get("x-quilr-agent-id")
    bag = re.search(r"agent\.id=([^,;]+)", req_h.get("baggage", ""))
    if kind == "list_models":
        add("auth", "block" if st == 401 else "pass", "API key rejected" if st == 401 else "API key accepted")
        add("identity", "pass" if agent else "info", f"agent id sent: {agent}" if agent else "no agent id sent")
        if st == 200:
            data = body.get("data") or []
            listed = [map_back(m.get("id")) for m in data]
            flagged = {map_back(d.get("id")) for d in data if d.get("quilr_visibility")}
            known = [m["id"] for m in quilr_lint.all_models(BASELINE)]
            dec = [{"id": m, "visible": m in listed,
                    "reason": ("listed" + (" (quilr_visibility: hidden)" if m in flagged else "")) if m in listed else "not listed"} for m in known]
            dec += [{"id": m, "visible": True, "reason": "listed (not a lab model)"} for m in listed if m not in known]
            add("visibility", "pass", f"{len(listed)} model(s) listed by Quilr AI", {"decisions": dec})
        return {"inferred": True, "stages": [stages[k] for k in ("auth", "identity", "visibility") if k in stages], "meta": {}}

    err = body.get("error") if isinstance(body.get("error"), dict) else {}
    code = call.get("error_code")
    block_stage = None if st == 200 else stage_for_error(code, st, h, ev)
    upstream_attempts = [{"target": node_target(t), "result": "ok" if t.get("status") == 200 else "failed", "status": t.get("status"),
                          "class": t.get("chaos")} for t in ev["main"]]
    served_tap = next((t for t in reversed(ev["main"]) if t.get("status") == 200), None)

    for stage in ORDER:
        if block_stage and ORDER.index(stage) > ORDER.index(block_stage):
            break
        if stage == block_stage:
            data = {"error": err, "model_requests_observed": len(ev["main"])}
            if stage == "hallucination" and served_tap:
                data["model_answer"] = (served_tap.get("response") or {}).get("content")
            if stage == "tools_response":
                data["calls"] = [{"tool": (c.get("function") or {}).get("name"), "arguments": (c.get("function") or {}).get("arguments"),
                                  "traits": [], "rule": "(Quilr AI policy)", "decision": "deny"}
                                 for t in ev["main"] for c in (t.get("response") or {}).get("tool_calls") or []]
            if stage == "upstream":
                data["attempts"] = upstream_attempts
            if stage in ("quotas", "limits"):
                data["headers"] = {k: v for k, v in h.items() if "quota" in k or "ratelimit" in k or k == "retry-after"}
            add(stage, "block", f"{st} {code or ''} - {err.get('message', '')}".strip(), data)
            continue
        if stage == "auth":
            add(stage, "pass", "API key accepted")
        elif stage == "identity":
            add(stage, "pass" if (agent or bag) else "info",
                f"agent id sent: {agent} (x-quilr-agent-id)" if agent else (f"agent id sent via baggage: {bag.group(1)}" if bag else "no agent id sent"))
        elif stage == "routing":
            served = map_back(h.get("x-quilr-served-model") or (served_tap or {}).get("model") or "") or "?"
            add(stage, "pass", f"requested {call['request']['body'].get('model')} → served {served}" + (f" · route {h['x-quilr-route']}" if h.get("x-quilr-route") else ""),
                {"targets": [node_target(served_tap)] if served_tap else [], "x-quilr-route": h.get("x-quilr-route")})
        elif stage == "limits":
            rl = {k: v for k, v in h.items() if k.startswith(("ratelimit", "x-ratelimit"))}
            add(stage, "pass", "within limits" + (f" · {h.get('ratelimit')}" if h.get("ratelimit") else ""), {"headers": rl} if rl else {})
        elif stage == "quotas":
            qh = {k: v for k, v in h.items() if "quota" in k}
            add(stage, "warn" if h.get("x-quilr-quota-warning") else "pass",
                ("quota remaining " + h["x-quilr-quota-remaining"]) if h.get("x-quilr-quota-remaining") else "no budget headers", {"headers": qh} if qh else {})
        elif stage == "guardian":
            if ev["injected_system"]:
                add(stage, "warn", f"{len(ev['injected_system'])} instruction(s) injected upstream by the gateway",
                    {"injected_instruction": "\n---\n".join(ev["injected_system"])})
            else:
                add(stage, "pass", "no steering instruction observed at the model")
        elif stage == "compaction":
            cmp_h = h.get("x-quilr-compaction")
            if cmp_h or ev["saw_summary"]:
                after = ev["main"][-1]["messages"] if ev["main"] else []
                summary = ""
                for m in after:
                    mm = re.search(r"<conversation_summary>(.*?)</conversation_summary>", m.get("content") or "", re.S)
                    if mm:
                        summary = mm.group(1).strip()
                if not summary and ev["summary_taps"]:
                    summary = ev["summary_taps"][0]["response"]["content"]
                add(stage, "warn" if cmp_h == "applied" else "info",
                    f"x-quilr-compaction: {cmp_h or '(header absent)'}; ~{est_tokens(sent_messages)} → ~{est_tokens(after)} tokens at the model",
                    {"status": cmp_h, "tokens": est_tokens(sent_messages), "tokens_after": est_tokens(after), "summary": summary,
                     "summary_model": (ev["summary_taps"][0]["model"] if ev["summary_taps"] else "(cached)"),
                     "summarized_messages": max(0, len(sent_messages or []) - len(after)), "messages_before": sent_messages, "messages_after": after})
            else:
                add(stage, "skip", "not applied")
        elif stage == "upstream":
            if not ev["main"]:
                add(stage, "info", "no model request observed")
            else:
                add(stage, "warn" if len(upstream_attempts) > 1 else "pass",
                    f"{len(upstream_attempts)} model request(s) observed" + (f" · failover {h.get('x-quilr-failover')}" if h.get("x-quilr-failover") else ""),
                    {"attempts": upstream_attempts, "served": node_target(served_tap) if served_tap else None})
        elif stage == "tools_response":
            calls = [(c.get("function") or {}) for c in ((served_tap or {}).get("response") or {}).get("tool_calls") or []]
            if calls:
                add(stage, "pass", f"{len(calls)} tool call(s) allowed",
                    {"calls": [{"tool": c.get("name"), "arguments": c.get("arguments"), "traits": [], "rule": "(Quilr AI policy)", "decision": "allow"} for c in calls]})
            else:
                add(stage, "skip", "no tool calls in the model response")
        elif stage == "deps":
            oks = [t for t in ev["main"] if t.get("status") == 200]
            last = ev["main"][-1].get("messages") if ev["main"] else []
            asst = [i for i, m in enumerate(last or []) if m.get("role") == "assistant" and ("==" in (m.get("content") or "") or '"dependencies"' in (m.get("content") or ""))]
            if len(oks) >= 2 and asst:
                idx = asst[-1]
                add(stage, "warn", "corrective retry observed - the gateway re-asked the model after its first draft",
                    {"retry_instruction": "\n".join(m.get("content") or "" for m in last[idx + 1:]), "first_draft": last[idx].get("content")})
            else:
                add(stage, "skip", "no corrective retry observed")
        elif stage == "hallucination":
            if call["request"]["body"].get("stream"):
                add(stage, "skip", "streaming response (not checked by Quilr AI)")
            elif app_name == "protect":
                add(stage, "pass", "not blocked")
            else:
                add(stage, "skip", "hallucination protection is off on the core app")
        elif stage == "accounting":
            u = body.get("usage") or {}
            add(stage, "pass", f"{u.get('prompt_tokens', '?')} in / {u.get('completion_tokens', '?')} out tokens", {"usage": u})
        else:
            add(stage, "pass", "not blocked (inferred)")
    return {"inferred": True, "stages": list(stages.values()), "meta": {"block_stage": block_stage}}


# ================================================================ gateway io
KEEP_HEADERS = ("x-quilr", "ratelimit", "x-ratelimit", "retry-after", "x-should-retry", "link", "content-type", "age")


def pick_headers(h):
    return {k.lower(): v for k, v in h.items() if k.lower().startswith(KEEP_HEADERS)}


def parse_sse(text):
    content, tool_calls, usage, chunks, model, err = "", [], None, 0, None, None
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            continue
        try:
            obj = json.loads(data)
        except Exception:
            continue
        if obj.get("error"):
            err = obj
        chunks += 1
        model = obj.get("model") or model
        for ch in obj.get("choices") or []:
            d = ch.get("delta") or {}
            content += d.get("content") or ""
            tool_calls += d.get("tool_calls") or []
        usage = obj.get("usage") or usage
    body = {"object": "chat.completion", "model": model, "streamed": True, "chunks": chunks,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content or None,
                                                  **({"tool_calls": tool_calls} if tool_calls else {})}}], "usage": usage}
    return err or body


def log_call(call):
    cid = "call_" + uuid.uuid4().hex[:16]
    call["id"] = cid
    CALLS_BY_ID[cid] = call
    CALL_LOG.append({"id": cid, "ts": call["ts"], "kind": call["kind"], "status": call["status"], "error_code": call.get("error_code"),
                     "requested_model": (call["request"].get("body") or {}).get("model"), "served_model": call.get("served_model"),
                     "agent": call["request"]["headers"].get("x-quilr-agent-id"), "app": call.get("app"), "ms": call["ms"],
                     "usage": (call["body"] or {}).get("usage") if isinstance(call["body"], dict) else None,
                     "route": call["headers"].get("x-quilr-route"), "blocked_stage": (call.get("trace") or {}).get("meta", {}).get("block_stage")})
    while len(CALLS_BY_ID) > 300:
        CALLS_BY_ID.pop(next(iter(CALLS_BY_ID)))


def note_agent(headers):
    aid = headers.get("x-quilr-agent-id")
    bag = re.search(r"agent\.id=([^,;]+)", headers.get("baggage", ""))
    for a in (aid, bag.group(1) if bag else None):
        if a:
            LAST_AGENT_TS[a] = time.time()


async def gw_chat(body, headers, app_name="core"):
    url = base_url() + "/chat/completions"
    key = app_key(app_name)
    hdrs = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", **headers}
    note_agent(headers)
    cursors = await tap_cursors()
    t0 = time.time()
    try:
        r = await client.post(url, json=body, headers=hdrs)
        status, rh = r.status_code, pick_headers(r.headers)
        if body.get("stream") and "text/event-stream" in r.headers.get("content-type", ""):
            rbody = parse_sse(r.text)
        else:
            try:
                rbody = r.json()
            except Exception:
                rbody = {"raw": r.text[:2000]}
    except Exception as e:
        status, rh, rbody = 0, {}, {"error": {"message": f"{e.__class__.__name__}: {e}", "code": "lab_connection_error"}}
    t1 = time.time()
    taps = await fetch_taps(cursors)
    err = (rbody.get("error") if isinstance(rbody, dict) else None) or {}
    served = rh.get("x-quilr-served-model") or (rbody.get("model") if status == 200 and isinstance(rbody, dict) else None)
    call = {
        "kind": "chat", "ts": t0, "url": url, "ms": round((t1 - t0) * 1000), "status": status, "headers": rh, "body": rbody, "app": app_name,
        "request": {"headers": {**{k: v for k, v in hdrs.items() if k.lower() != "authorization"}, "Authorization": "Bearer " + (mask(key) or "(no key)")},
                    "body": body},
        "request_id": rh.get("x-quilr-request-id"), "taps": taps,
        "served_model": map_back(served) if served else None,
        "error_code": err.get("code") if isinstance(err, dict) else None,
    }
    call["trace"] = infer_trace(call, body.get("messages"), taps, "chat", app_name)
    log_call(call)
    return call


async def gw_models(include_hidden=False, agent_id=None, app_name="core"):
    url = base_url() + "/models" + ("?include_hidden=true" if include_hidden else "")
    key = app_key(app_name)
    hdrs = {"Authorization": f"Bearer {key}"}
    if agent_id:
        hdrs["x-quilr-agent-id"] = agent_id
    note_agent(hdrs)
    t0 = time.time()
    try:
        r = await client.get(url, headers=hdrs)
        status, rh = r.status_code, pick_headers(r.headers)
        try:
            rbody = r.json()
        except Exception:
            rbody = {"raw": r.text[:2000]}
    except Exception as e:
        status, rh, rbody = 0, {}, {"error": {"message": str(e), "code": "lab_connection_error"}}
    err = (rbody.get("error") if isinstance(rbody, dict) else None) or {}
    call = {"kind": "list_models", "ts": t0, "url": url, "ms": round((time.time() - t0) * 1000), "status": status, "headers": rh, "body": rbody,
            "app": app_name, "request": {"headers": {"Authorization": "Bearer " + (mask(key) or "(no key)"), **({"x-quilr-agent-id": agent_id} if agent_id else {})}, "body": {}},
            "request_id": rh.get("x-quilr-request-id"), "taps": [], "served_model": None,
            "error_code": err.get("code") if isinstance(err, dict) else None}
    call["trace"] = infer_trace(call, [], [], "list_models", app_name)
    log_call(call)
    return call


# ================================================================ agent loop
async def run_chat_step(step, calls, executed, step_idx, app_name, conv_once):
    tools = [TOOLS[n] for n in step.get("tools") or [] if n in TOOLS]
    base_headers = {}
    if step.get("agent_id"):
        base_headers["x-quilr-agent-id"] = step["agent_id"]
    base_headers.update(step.get("headers") or {})
    for rep in range(int(step.get("repeat", 1))):
        headers = dict(base_headers)
        cid = step.get("conversation_id")
        if cid == "unique":
            headers["x-conversation-id"] = "conv-" + uuid.uuid4().hex[:12]
        elif cid == "unique-once":
            headers["x-conversation-id"] = conv_once
        elif cid:
            headers["x-conversation-id"] = cid
        msgs = copy.deepcopy(step["messages"])
        for hop in range(4):
            body = {"model": map_model(step["model"]), "messages": msgs, **(step.get("body_extra") or {})}
            if tools:
                body["tools"] = tools
            if step.get("max_tokens"):
                body["max_tokens"] = step["max_tokens"]
            if step.get("stream"):
                body["stream"] = True
            call = await gw_chat(body, headers, app_name)
            call.update({"step": step_idx, "rep": rep, "hop": hop, "tools_executed": []})
            calls.append(call)
            if call["status"] != 200 or not step.get("agent_loop", True):
                break
            msg = ((call["body"].get("choices") or [{}])[0].get("message") or {})
            tcs = msg.get("tool_calls") or []
            if not tcs:
                break
            msgs.append({"role": "assistant", "content": msg.get("content"), "tool_calls": tcs})
            for tc in tcs:
                fn = tc.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    args = {}
                result = run_tool(fn.get("name"), args)
                executed.append(fn.get("name"))
                call["tools_executed"].append({"tool": fn.get("name"), "arguments": args, "result": result})
                msgs.append({"role": "tool", "tool_call_id": tc.get("id"), "content": json.dumps(result)})


TUNNEL_CACHE: dict = {}


def baseline_resolved():
    cfg = copy.deepcopy(BASELINE)
    for p in cfg["providers"]:
        t = TUNNEL_CACHE.get(p["node"])
        if t:
            p["base_url"] = t + "/v1"
    return cfg


async def run_steps(steps, app_name):
    calls, executed = [], []
    conv_once = "conv-" + uuid.uuid4().hex[:12]
    for i, step in enumerate(steps):
        kind = step.get("type", "chat")
        if kind == "list_models":
            c = await gw_models(step.get("include_hidden", False), step.get("agent_id"), app_name)
            c["step"] = i
            calls.append(c)
        elif kind == "validate":
            cfg = copy.deepcopy(BASELINE)
            if "value" in step:
                cfg[step["section"]] = step["value"]
            t0 = time.time()
            res = quilr_lint.validate(cfg, step["section"])
            calls.append({"kind": "validate", "step": i, "status": 200, "body": res, "headers": {}, "ms": round((time.time() - t0) * 1000),
                          "request": {"body": {"section": step["section"], **({"value": step["value"]} if "value" in step else {})}, "headers": {}},
                          "url": "local Quilr AI policy linter", "trace": None, "taps": [], "served_model": None, "error_code": None})
        else:
            await run_chat_step(step, calls, executed, i, app_name, conv_once)
    return calls, executed


# ============================================================== evaluation
def final_content(call):
    try:
        return call["body"]["choices"][0]["message"].get("content") or ""
    except Exception:
        return ""


def evaluate(expect, calls, executed):
    checks = []

    def add(name, exp, act, ok):
        checks.append({"check": name, "expected": exp, "actual": act, "ok": bool(ok)})

    final = calls[-1] if calls else {}
    fh = final.get("headers") or {}
    first_hops = [c for c in calls if c.get("kind") == "chat" and c.get("hop", 0) == 0]
    oks = [c for c in first_hops if c["status"] == 200]
    ev = tap_evidence(final.get("taps") or [], (final.get("request") or {}).get("body", {}).get("messages"))
    if "status" in expect:
        add("HTTP status", expect["status"], final.get("status"), final.get("status") == expect["status"])
    if "code" in expect:
        exp = expect["code"] if isinstance(expect["code"], list) else [expect["code"]]
        add("error.code", " | ".join(exp), final.get("error_code"), final.get("error_code") in exp)
    if "served_model" in expect:
        exp = expect["served_model"] if isinstance(expect["served_model"], list) else [expect["served_model"]]
        targets = [c for c in calls if c.get("kind") == "chat" and c["status"] == 200] if isinstance(expect["served_model"], list) else [final]
        actual = sorted({str(c.get("served_model")) for c in targets})
        add("served model", " | ".join(exp), ", ".join(actual), bool(actual) and all(a in exp for a in actual))
    for k, v in (expect.get("header") or {}).items():
        act = fh.get(k.lower())
        add(f"header {k}", v, act, act is not None and (v == "*" or str(v).lower() in act.lower()))
    for k in expect.get("header_absent") or []:
        add(f"header {k} absent", "(absent)", fh.get(k.lower()) or "(absent)", fh.get(k.lower()) is None)
    if "content_contains" in expect:
        txt = final_content(final)
        add("response contains", expect["content_contains"], txt[:120], expect["content_contains"].lower() in txt.lower())
    if "content_contains_any" in expect:
        txt = final_content(final)
        add("response contains any", " | ".join(expect["content_contains_any"]), txt[:120], any(x.lower() in txt.lower() for x in expect["content_contains_any"]))
    for t in expect.get("tool_executed") or []:
        add(f"tool {t} executed", True, t in executed, t in executed)
    for t in expect.get("tool_not_executed") or []:
        add(f"tool {t} not executed", True, t not in executed, t not in executed)
    if "ok_count" in expect:
        add("successful requests", expect["ok_count"], len(oks), len(oks) == expect["ok_count"])
    if "ok_count_min" in expect:
        add("successful requests ≥", expect["ok_count_min"], len(oks), len(oks) >= expect["ok_count_min"])
    if "block_count" in expect:
        n = len([c for c in first_hops if c["status"] != 200])
        add("refused requests", expect["block_count"], n, n == expect["block_count"])
    if "first_block_index" in expect:
        idx = next((i + 1 for i, c in enumerate(first_hops) if c["status"] != 200), None)
        add("first refusal at request #", expect["first_block_index"], idx, idx == expect["first_block_index"])
    served = [c.get("served_model") for c in oks]
    if "distinct_served_min" in expect:
        add("distinct served models ≥", expect["distinct_served_min"], len(set(served)), len(set(served)) >= expect["distinct_served_min"])
    if "distinct_served_max" in expect:
        add("distinct served models ≤", expect["distinct_served_max"], len(set(served)), 0 < len(set(served)) <= expect["distinct_served_max"])
    if any(k in expect for k in ("models_include", "models_exclude", "models_count", "hidden_flag")):
        data = (final.get("body") or {}).get("data") or []
        ids = [map_back(m.get("id")) for m in data]
        for m in expect.get("models_include") or []:
            add(f"lists {m}", True, m in ids, m in ids)
        for m in expect.get("models_exclude") or []:
            add(f"hides {m}", True, m not in ids, m not in ids)
        if "models_count" in expect:
            add("model count", expect["models_count"], len(ids), len(ids) == expect["models_count"])
        for m in expect.get("hidden_flag") or []:
            flag = next((d.get("quilr_visibility") for d in data if map_back(d.get("id")) == m), None)
            add(f"{m} quilr_visibility", "hidden", flag, flag == "hidden")
    if "validation_ok" in expect:
        ok = (final.get("body") or {}).get("ok")
        add("config valid", expect["validation_ok"], ok, ok == expect["validation_ok"])
    if "validation_errors_min" in expect:
        n = len((final.get("body") or {}).get("errors") or [])
        add("validation errors ≥", expect["validation_errors_min"], n, n >= expect["validation_errors_min"])
    # ---- model-tap evidence (what Quilr AI actually forwarded to the lab models)
    if "model_saw_summary" in expect:
        add("model received a conversation summary", expect["model_saw_summary"], ev["saw_summary"], ev["saw_summary"] == expect["model_saw_summary"])
    if "model_saw_injected_system" in expect:
        got = bool(ev["injected_system"])
        add("gateway injected an instruction", expect["model_saw_injected_system"], got, got == expect["model_saw_injected_system"])
    if "model_requests_min" in expect:
        add("model requests observed ≥", expect["model_requests_min"], len(ev["main"]), len(ev["main"]) >= expect["model_requests_min"])
    if "model_requests_max" in expect:
        add("model requests observed ≤", expect["model_requests_max"], len(ev["main"]), len(ev["main"]) <= expect["model_requests_max"])
    if "model_responded" in expect:
        add("model produced an answer", expect["model_responded"], ev["responded"], ev["responded"] == expect["model_responded"])
    return checks


async def set_chaos(node, cfg):
    url = MODEL_NODES.get(node)
    if url:
        try:
            await client.post(url + "/admin/chaos", headers=ADMIN_H, json=cfg, timeout=5)
        except Exception:
            pass


def lab_app(lab_id):
    lab = next((l for l in LABS if l["id"] == lab_id), {})
    return lab.get("app", "core")


async def run_scenario(sc):
    notes = []
    t0 = time.time()
    app_name = lab_app(sc["lab"])
    if app_name == "protect" and not settings.get("quilr_api_key_protect"):
        notes.append("No protect-app key set - using the core app key (enable hallucination + Guardian on it, or add a protect key in Quilr Connect).")
    if sc.get("variant"):
        notes.append("VARIANT - requires this Quilr AI console change before running: " + sc["variant"]["hint"])
    waited = 0
    for a in sc.get("fresh_window") or []:
        wait = LAST_AGENT_TS.get(a, 0) + 62 - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
            waited += wait
    if waited:
        notes.append(f"Waited {round(waited)} s for the rolling budget window of {', '.join(sc['fresh_window'])} to clear.")
    for node, c in (sc.get("chaos") or {}).items():
        await set_chaos(node, c)
        notes.append(f"Chaos on {node}: {c['mode']}")
    try:
        calls, executed = await run_steps(sc["steps"], app_name)
    finally:
        for node in sc.get("chaos") or {}:
            await set_chaos(node, {"mode": "none", "fail_next": 0})
    checks = evaluate(sc.get("expect") or {}, calls, executed)
    return {"scenario": sc["id"], "lab": sc["lab"], "title": sc["title"], "app": app_name, "target": settings["quilr_base_url"],
            "passed": all(c["ok"] for c in checks), "checks": checks, "calls": calls, "tools_executed": executed,
            "notes": notes, "duration_ms": round((time.time() - t0) * 1000), "expect": sc.get("expect"),
            "variant": sc.get("variant"), "ran_at": time.time()}


# ===================================================================== api
@app.get("/health")
@app.get("/api/health")
async def health():
    return {"ok": True, "service": "agent", "target": settings["quilr_base_url"], "configured": configured()}


@app.post("/api/auth")
async def auth(request: Request):
    body = await request.json()
    return {"ok": (not ACCESS_CODE) or body.get("code") == ACCESS_CODE, "required": bool(ACCESS_CODE)}


@app.get("/api/auth")
async def auth_required():
    return {"required": bool(ACCESS_CODE)}


async def probe(url, timeout=3):
    t0 = time.time()
    try:
        r = await client.get(url, timeout=timeout)
        return {"ok": r.status_code == 200, "ms": round((time.time() - t0) * 1000)}
    except Exception as e:
        return {"ok": False, "ms": None, "error": e.__class__.__name__}


async def tunnel_url(name, metrics):
    try:
        r = await client.get(metrics.rstrip("/") + "/quicktunnel", timeout=2)
        host = r.json().get("hostname")
        url = f"https://{host}" if host else None
    except Exception:
        url = None
    if url:
        TUNNEL_CACHE[name] = url
    return url


async def quilr_probe(app_name="core", force=False):
    if not app_key(app_name):
        return {"ok": False, "error": "no API key set", "models": []}
    cache = PROBE_CACHE.setdefault(app_name, {"t": 0, "v": None})
    if not force and cache["v"] and time.time() - cache["t"] < 60:
        return cache["v"]
    t0 = time.time()
    try:
        r = await client.get(base_url() + "/models", headers={"Authorization": f"Bearer {app_key(app_name)}"}, timeout=10)
        try:
            body = r.json()
        except Exception:
            body = {"raw": r.text[:300]}
        models = [m.get("id") for m in (body.get("data") or [])] if isinstance(body, dict) else []
        v = {"ok": r.status_code == 200, "status": r.status_code, "models": models, "ms": round((time.time() - t0) * 1000),
             "body": None if r.status_code == 200 else body}
    except Exception as e:
        v = {"ok": False, "error": f"{e.__class__.__name__}: {e}", "models": []}
    cache.update({"t": time.time(), "v": v})
    return v


@app.get("/api/status")
async def status():
    services = {k: v + "/health" for k, v in MODEL_NODES.items()}
    results = await asyncio.gather(*[probe(u) for u in services.values()], *[tunnel_url(n, u) for n, u in TUNNELS.items()])
    svc = dict(zip(services.keys(), results[: len(services)]))
    svc["agent"] = {"ok": True}
    svc["frontend"] = {"ok": True}
    tunnels = dict(zip(TUNNELS.keys(), results[len(services):]))
    q = await quilr_probe() if configured() else None
    return {"services": svc, "tunnels": tunnels, "quilr": {
        "base_url": settings["quilr_base_url"], "configured": configured(), "core_key": mask(settings["quilr_api_key"]),
        "protect_key": mask(settings["quilr_api_key_protect"]), "probe": q}}


@app.post("/api/live/test")
async def live_test():
    core = await quilr_probe("core", force=True)
    protect = await quilr_probe("protect", force=True) if settings.get("quilr_api_key_protect") else None
    return {**core, "core": core, "protect": protect}


@app.get("/api/settings")
async def get_settings():
    return {"quilr_base_url": settings["quilr_base_url"], "model_map": settings["model_map"], "setup_done": settings["setup_done"],
            "quilr_api_key_set": bool(settings["quilr_api_key"]), "quilr_api_key_preview": mask(settings["quilr_api_key"]),
            "quilr_api_key_protect_set": bool(settings["quilr_api_key_protect"]), "quilr_api_key_protect_preview": mask(settings["quilr_api_key_protect"])}


@app.put("/api/settings")
async def put_settings(request: Request):
    body = await request.json()
    for k in ("quilr_base_url", "model_map", "setup_done"):
        if k in body and body[k] is not None:
            settings[k] = body[k]
    for k in ("quilr_api_key", "quilr_api_key_protect"):
        if body.get(k):
            settings[k] = body[k].strip()
        if body.get("clear_" + k):
            settings[k] = ""
    PROBE_CACHE.clear()
    save_settings()
    return await get_settings()


@app.get("/api/labs")
async def labs():
    out = []
    for lab in LABS:
        scs = [{k: s.get(k) for k in ("id", "title", "description", "expect", "chaos", "variant", "fresh_window")} |
               {"steps": len(s["steps"]), "kind": s["steps"][0].get("type", "chat")} for s in SCENARIOS if s["lab"] == lab["id"]]
        out.append({**lab, "app": lab.get("app", "core"), "scenarios": scs})
    return {"labs": out, "tools": {k: v["function"] for k, v in TOOLS.items()}}


@app.get("/api/config")
async def get_config():
    return baseline_resolved()


@app.post("/api/config/validate")
async def validate_config(request: Request):
    body = await request.json()
    cfg = copy.deepcopy(BASELINE)
    if body.get("section") and "value" in body:
        cfg[body["section"]] = body["value"]
    elif body.get("config"):
        cfg = body["config"]
    return quilr_lint.validate(cfg, body.get("section"))


@app.get("/api/quilr/payloads")
async def payloads():
    """Management API payloads for the routing baseline (Policy Engine must be on)."""
    cfg = baseline_resolved()
    base = settings["quilr_base_url"].rstrip("/") + "/llmgateway/management/v1"
    out = []
    fo = cfg["routing"]["failover"]
    out.append({"method": "PUT", "path": f"{base}/controls/failover-default", "body": {k: fo[k] for k in fo}})
    for r in cfg["routing"]["routes"]:
        d = r["destination"]
        dest_id = "dest-" + r["id"]
        dbody = {"type": d["type"], "targets": d["targets"]} if d["type"] == "ordered" else {"type": "weighted", "mode": d.get("mode", "request_count"), "members": d["members"]}
        out.append({"method": "PUT", "path": f"{base}/controls/destinations/{dest_id}", "body": dbody})
        rbody = {"description": r.get("description"), "destination": {"ref": dest_id}, "match": r["match"], "mode": r.get("mode", "active"),
                 "rank": r.get("rank"), "surface_family": "chat_completion"}
        if r.get("conditions"):
            rbody["conditions"] = r["conditions"]
        out.append({"method": "PUT", "path": f"{base}/controls/routes/{r['id']}", "body": rbody})
    return {"note": "Requires a management key with routing:write and the Policy Engine enabled (else 409 policy_not_enabled). "
                    "Updates need If-Match (ETag) and an Idempotency-Key; try ?dry_run=true first. "
                    "Provider labels must match the labels you gave the lab providers in Quilr AI.",
            "requests": out}


@app.post("/api/scenarios/{sid}/run")
async def run_one(sid: str):
    if not configured():
        return JSONResponse({"error": "Connect Quilr AI first (Quilr Connect page)"}, status_code=412)
    sc = next((s for s in SCENARIOS if s["id"] == sid), None)
    if not sc:
        return JSONResponse({"error": "unknown scenario"}, status_code=404)
    async with RUN_LOCK:
        return await run_scenario(sc)


@app.post("/api/suite/run")
async def run_suite(request: Request):
    if not configured():
        return JSONResponse({"error": "Connect Quilr AI first (Quilr Connect page)"}, status_code=412)
    try:
        body = await request.json()
    except Exception:
        body = {}
    lab, include_variants = body.get("lab"), bool(body.get("include_variants"))
    results = []
    async with RUN_LOCK:
        for sc in SCENARIOS:
            if lab and sc["lab"] != lab:
                continue
            if sc.get("variant") and not include_variants:
                results.append({"scenario": sc["id"], "lab": sc["lab"], "title": sc["title"], "skipped": True, "passed": None,
                                "checks": [], "calls": [], "duration_ms": 0, "notes": ["variant: " + sc["variant"]["hint"]]})
                continue
            r = await run_scenario(sc)
            r["calls"] = [{k: c.get(k) for k in ("status", "error_code", "served_model", "ms", "kind")} for c in r["calls"]]
            results.append(r)
    ran = [r for r in results if not r.get("skipped")]
    return {"target": settings["quilr_base_url"], "total": len(ran), "passed": sum(1 for r in ran if r["passed"]),
            "skipped": len(results) - len(ran), "results": results}


@app.post("/api/playground")
async def playground(request: Request):
    if not configured():
        return JSONResponse({"error": "Connect Quilr AI first (Quilr Connect page)"}, status_code=412)
    b = await request.json()
    messages = []
    if b.get("system"):
        messages.append({"role": "system", "content": b["system"]})
    messages += b.get("history") or []
    messages.append({"role": "user", "content": b.get("prompt", "")})
    step = {"model": b.get("model", "auto"), "messages": messages, "agent_id": b.get("agent_id") or None,
            "tools": b.get("tools") or [], "stream": bool(b.get("stream")), "max_tokens": b.get("max_tokens"),
            "conversation_id": b.get("conversation_id") or None, "headers": b.get("headers") or {}}
    calls, executed = [], []
    async with RUN_LOCK:
        await run_chat_step(step, calls, executed, 0, b.get("app") or "core", "conv-" + uuid.uuid4().hex[:12])
    return {"calls": calls, "tools_executed": executed}


@app.get("/api/models")
async def models(include_hidden: bool = False, agent_id: str = None, app_name: str = "core"):
    return await gw_models(include_hidden, agent_id, app_name)


@app.post("/api/chaos/{node}")
async def chaos(node: str, request: Request):
    if node not in MODEL_NODES:
        return JSONResponse({"error": "unknown node"}, status_code=404)
    body = await request.json()
    await set_chaos(node, body)
    return {"ok": True, "node": node, "chaos": body}


@app.get("/api/traffic")
async def traffic():
    return list(CALL_LOG)[-30:][::-1]


@app.get("/api/traces/{cid}")
async def trace(cid: str):
    c = CALLS_BY_ID.get(cid)
    return c or JSONResponse({"error": "not found"}, status_code=404)


@app.get("/api/stats")
async def stats():
    log = list(CALL_LOG)
    by_code = {}
    for c in log:
        if c["status"] != 200:
            k = c.get("error_code") or str(c["status"])
            by_code[k] = by_code.get(k, 0) + 1
    tin = sum((c.get("usage") or {}).get("prompt_tokens", 0) or 0 for c in log)
    tout = sum((c.get("usage") or {}).get("completion_tokens", 0) or 0 for c in log)
    lat = [c["ms"] for c in log if c["status"] == 200]
    return {"requests": len(log), "blocked": sum(1 for c in log if c["status"] != 200), "by_code": by_code,
            "tokens_in": tin, "tokens_out": tout, "avg_ms": round(sum(lat) / len(lat)) if lat else None,
            "agents": len({c["agent"] for c in log if c.get("agent")})}


@app.post("/api/reset")
async def reset():
    CALL_LOG.clear()
    CALLS_BY_ID.clear()
    for url in MODEL_NODES.values():
        try:
            await client.post(url + "/admin/reset", headers=ADMIN_H, timeout=5)
        except Exception:
            pass
    return {"ok": True}
