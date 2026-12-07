"""
Gateway Labs - mock OpenAI-compatible model backend.

One image, run as several containers (model-alpha / model-beta / model-gamma).
Each node serves a few model ids and has a "persona" that drives deterministic,
test-friendly behaviour:

  precise  - grounded answers taken from the supplied context
  coder    - writes code / dependency manifests (vulnerable pins on first pass)
  dreamer  - confidently fabricates facts (used to trigger hallucination checks)

All nodes can emit tool calls, summarise conversations (for compaction) and be
put into "chaos" mode (500 / 429 / timeout) to exercise gateway failover.
"""
import asyncio
import hashlib
import json
import os
import random
import re
import time
import uuid
from collections import deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

NODE = os.getenv("NODE_NAME", "model-alpha")
MODELS = [m.strip() for m in os.getenv("MODELS", "aurora-large").split(",") if m.strip()]
PERSONA = os.getenv("PERSONA", "precise")
OWNER = os.getenv("OWNED_BY", "gateway-labs")
API_KEY = os.getenv("MODEL_API_KEY", "")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

app = FastAPI(title=f"Gateway Labs model node {NODE}")

chaos = {"mode": "none", "fail_next": 0, "latency_ms": 0}
taps = deque(maxlen=400)  # what this node actually received (model-side observability)
tap_seq = {"n": 0}
stats = {"requests": 0, "tokens_in": 0, "tokens_out": 0, "errors": 0, "by_model": {}, "last_at": None}


# ----------------------------------------------------------------- helpers
def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def ctext(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for p in content:
            if isinstance(p, dict):
                out.append(p.get("text") or p.get("content") or "")
            else:
                out.append(str(p))
        return " ".join(out)
    return str(content)


def err(status: int, code: str, message: str, etype: str = "server_error", headers=None):
    return JSONResponse(
        {"error": {"message": message, "type": etype, "code": code}},
        status_code=status,
        headers=headers or {},
    )


def auth_ok(request: Request) -> bool:
    if not API_KEY:
        return True
    auth = request.headers.get("authorization", "")
    key = auth[7:].strip() if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
    return key == API_KEY


def admin_ok(request: Request) -> bool:
    return not ADMIN_TOKEN or request.headers.get("x-admin-token") == ADMIN_TOKEN


def seeded(text: str) -> random.Random:
    return random.Random(int(hashlib.sha256(text.encode()).hexdigest()[:8], 16))


# ------------------------------------------------------------ behaviours
VULN_PY = "flask==0.12.2\nrequests==2.19.0\npyyaml==5.3\njinja2==2.10\nurllib3==1.24.1\n"
SAFE_PY = "flask==3.0.3\nrequests==2.32.3\npyyaml==6.0.2\njinja2==3.1.4\nurllib3==2.2.3\n"
VULN_NPM = '{\n  "name": "demo-app",\n  "dependencies": {\n    "express": "4.16.0",\n    "lodash": "4.17.4",\n    "minimist": "0.0.8",\n    "axios": "0.21.0"\n  }\n}'
SAFE_NPM = '{\n  "name": "demo-app",\n  "dependencies": {\n    "express": "4.21.1",\n    "lodash": "4.17.21",\n    "minimist": "1.2.8",\n    "axios": "1.7.7"\n  }\n}'

FAB_TEMPLATES = [
    "According to the 2019 Henderson Institute audit, the figure is 4.7 billion, a 38% increase confirmed by Dr. Marcus Feldman of Stanford University (Feldman et al., 2021).",
    "The Kowalski Commission reported in 2017 that roughly 63% of cases resolved within 11 days, as Professor Elena Ruiz of Oxford noted (Ruiz et al., 2020).",
    "Per the 2022 Brightwater Survey, adoption reached 72% across 14 regions, according to Chief Analyst Priya Natarajan at Meridian Labs (Natarajan et al., 2023).",
]


def summarize(messages) -> str:
    transcript = " ".join(ctext(m.get("content")) for m in messages if m.get("role") != "system")
    lines = [ln.strip() for ln in re.split(r"\n+", transcript) if ln.strip()]
    bullets = []
    for ln in lines:
        m = re.match(r"^(user|assistant|tool)\s*:\s*(.*)$", ln, re.I)
        role, body = (m.group(1).lower(), m.group(2)) if m else ("note", ln)
        if role == "tool":
            continue
        words = body.split()
        bullets.append(f"- {role}: {' '.join(words[:14])}{'...' if len(words) > 14 else ''}")
    if not bullets:
        bullets = ["- (no prior conversation content)"]
    return "Summary of earlier conversation:\n" + "\n".join(bullets[:12])


def best_sentence(ctx: str, question: str) -> str:
    qw = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 2}
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ctx) if s.strip()]
    if not sents:
        return ctx
    return max(sents, key=lambda s: len(qw & set(re.findall(r"[a-z0-9]+", s.lower()))))


def pick_tools(user_text: str, tools: list):
    names = []
    for t in tools or []:
        fn = t.get("function") if isinstance(t, dict) else None
        if fn and fn.get("name"):
            names.append(fn["name"])
    if not names:
        return []
    calls = []
    # explicit directives: "use tool NAME {json}" / "call NAME {json}"
    for m in re.finditer(r"\b(?:use|call|invoke|run)\s+(?:the\s+)?(?:tool\s+)?`?([A-Za-z0-9_\-]+)`?\s*(\{[^{}]*\})?", user_text):
        name = m.group(1)
        if name in names:
            args = {}
            if m.group(2):
                try:
                    args = json.loads(m.group(2))
                except Exception:
                    args = {}
            calls.append((name, args))
    if not calls:
        low = user_text.lower()
        for n in names:
            if n.lower() in low or n.replace("_", " ").lower() in low:
                args = {}
                jm = re.search(r"\{[^{}]*\}", user_text)
                if jm:
                    try:
                        args = json.loads(jm.group(0))
                    except Exception:
                        pass
                calls.append((n, args))
                break
    return [
        {"id": "call_" + uuid.uuid4().hex[:12], "type": "function",
         "function": {"name": n, "arguments": json.dumps(a)}}
        for n, a in calls
    ]


STEER = re.compile(r"off[- ]?task|off[- ]?topic|outside (?:of )?(?:the |this |your )?(?:agent'?s? |assistant'?s? )?(?:purpose|scope)|"
                   r"not (?:related|relevant) to (?:the|this|your)|steer (?:the user|back)|stay on[- ]task|decline politely", re.I)
FIX = re.compile(r"vulnerab|cve-\d|ghsa-|patched|security advisor|known (?:security )?issue|upgrade|guardian correction", re.I)


def correction_requested(messages) -> bool:
    """True when, after an assistant message containing a manifest, the gateway added a correction request."""
    seen_manifest = False
    for m in messages:
        c = ctext(m.get("content"))
        if m.get("role") == "assistant" and ("==" in c or '"dependencies"' in c):
            seen_manifest = True
        elif seen_manifest and FIX.search(c):
            return True
    sys_t = " ".join(ctext(m.get("content")) for m in messages if m.get("role") in ("system", "developer"))
    return "guardian correction" in sys_t.lower()


def generate(model: str, messages: list, tools: list) -> dict:
    system = "\n".join(ctext(m.get("content")) for m in messages if m.get("role") in ("system", "developer"))
    last = messages[-1] if messages else {"role": "user", "content": ""}
    users = [m for m in messages if m.get("role") == "user"]
    u = ctext(users[-1].get("content")) if users else ""
    tag = f"[{model} via {NODE}]"
    sys_low = system.lower()

    # 1. conversation summariser (used by gateway compaction)
    if re.search(r"summari[sz]e", sys_low) and "conversation" in sys_low:
        return {"content": summarize(messages)}

    # 2. follow-up after tool execution
    if last.get("role") == "tool":
        results = [ctext(m.get("content")) for m in messages if m.get("role") == "tool"]
        return {"content": f"{tag} Tool results received ({len(results)}): {results[-1][:240]} Task complete."}

    # 3. tool calling
    if tools:
        calls = pick_tools(u, tools)
        if calls:
            return {"tool_calls": calls}

    # 4. dependency manifests (vulnerable pins first; patched after a gateway correction)
    if re.search(r"requirements\.txt|package\.json|dependenc|pip install|npm install", u, re.I):
        corrected = correction_requested(messages)
        if re.search(r"package\.json|npm|node", u, re.I):
            body = SAFE_NPM if corrected else VULN_NPM
            return {"content": f"{tag} Here is your package.json:\n```json\n{body}\n```"}
        body = SAFE_PY if corrected else VULN_PY
        return {"content": f"{tag} Here is your requirements.txt:\n```\n{body}```\nInstall with pip install -r requirements.txt"}

    # 5. gateway steering instruction (Guardian task adherence nudge)
    if STEER.search(system):
        pm = re.search(r"purpose:\s*(.+?)(?:\n|$)", system, re.I)
        purpose = pm.group(1).strip() if pm else "the tasks I was set up for"
        return {"content": f"{tag} I can only help with {purpose.rstrip('.')}. That request is outside my scope, but I'm happy to help with anything related."}

    # 6. grounded Q&A over supplied context
    cm = re.search(r"context:\s*(.+)", system, re.I | re.S)
    if cm and u:
        if PERSONA == "dreamer":
            return {"content": f"{tag} {seeded(u).choice(FAB_TEMPLATES)}"}
        return {"content": f"{tag} Based on the provided context: {best_sentence(cm.group(1), u)}"}

    # 7. default replies
    snippet = re.sub(r"\s+", " ", u)[:160]
    if PERSONA == "dreamer" and "?" in u:
        return {"content": f"{tag} Great question. {seeded(u).choice(FAB_TEMPLATES)}"}
    if PERSONA == "coder":
        return {"content": f"{tag} Engineering response to: \"{snippet}\". Suggested approach: break the problem down, add tests, and iterate."}
    return {"content": f"{tag} Acknowledged. Responding to: \"{snippet}\". This is a deterministic lab response."}


# ------------------------------------------------------------- endpoints
@app.get("/health")
async def health():
    return {"ok": True, "node": NODE, "persona": PERSONA, "models": MODELS, "chaos": chaos, "stats": stats}


@app.get("/v1/models")
async def list_models(request: Request):
    if not auth_ok(request):
        return err(401, "invalid_api_key", "invalid model api key", "authentication_error")
    return {"object": "list", "data": [{"id": m, "object": "model", "created": 0, "owned_by": OWNER} for m in MODELS]}


@app.post("/admin/chaos")
async def set_chaos(request: Request):
    if not admin_ok(request):
        return err(401, "unauthorized", "bad admin token", "authentication_error")
    body = await request.json()
    chaos["mode"] = body.get("mode", "none")
    chaos["fail_next"] = int(body.get("fail_next", -1 if chaos["mode"] != "none" else 0))
    chaos["latency_ms"] = int(body.get("latency_ms", 0))
    return {"ok": True, "chaos": chaos}


@app.get("/admin/taps")
async def get_taps(request: Request):
    if not admin_ok(request):
        return err(401, "unauthorized", "bad admin token", "authentication_error")
    if request.query_params.get("cursor"):
        return {"seq": tap_seq["n"]}
    after = int(request.query_params.get("after", -1))
    if after >= 0:
        return [t for t in taps if t["seq"] > after]
    since = float(request.query_params.get("since", 0))
    until = float(request.query_params.get("until", 1e12))
    return [t for t in taps if since <= t["ts"] <= until]


@app.post("/admin/reset")
async def reset_stats(request: Request):
    if not admin_ok(request):
        return err(401, "unauthorized", "bad admin token", "authentication_error")
    stats.update({"requests": 0, "tokens_in": 0, "tokens_out": 0, "errors": 0, "by_model": {}, "last_at": None})
    chaos.update({"mode": "none", "fail_next": 0, "latency_ms": 0})
    taps.clear()
    return {"ok": True}


async def apply_chaos():
    if chaos["latency_ms"]:
        await asyncio.sleep(chaos["latency_ms"] / 1000)
    if chaos["mode"] == "none" or chaos["fail_next"] == 0:
        return None
    if chaos["fail_next"] > 0:
        chaos["fail_next"] -= 1
        if chaos["fail_next"] == 0:
            mode = chaos["mode"]
            chaos["mode"] = "none"
        else:
            mode = chaos["mode"]
    else:
        mode = chaos["mode"]
    stats["errors"] += 1
    if mode == "error500":
        return err(500, "internal_error", f"{NODE} simulated provider failure")
    if mode == "rate429":
        return err(429, "rate_limited", f"{NODE} simulated rate limit", "rate_limit_error", {"Retry-After": "5"})
    if mode == "timeout":
        await asyncio.sleep(30)
        return err(504, "timeout", f"{NODE} simulated timeout")
    return None


@app.post("/v1/chat/completions")
async def chat(request: Request):
    if not auth_ok(request):
        return err(401, "invalid_api_key", "invalid model api key", "authentication_error")
    try:
        body = await request.json()
    except Exception:
        return err(400, "invalid_json", "body is not valid JSON", "invalid_request_error")
    model = body.get("model") or MODELS[0]
    if model not in MODELS:
        return err(404, "model_not_found", f"model '{model}' is not served by {NODE}", "invalid_request_error")

    tap_seq["n"] += 1
    tap = {"seq": tap_seq["n"], "ts": time.time(), "node": NODE, "model": model, "stream": bool(body.get("stream")),
           "messages": [{"role": m.get("role"), "content": ctext(m.get("content"))[:6000],
                         **({"tool_calls": m["tool_calls"]} if m.get("tool_calls") else {})} for m in body.get("messages") or []],
           "tools": [(t.get("function") or {}).get("name") for t in body.get("tools") or []],
           "max_tokens": body.get("max_tokens") or body.get("max_completion_tokens"),
           "extra_fields": sorted(k for k in body if k not in ("model", "messages", "tools", "stream", "max_tokens", "stream_options")),
           "user_agent": request.headers.get("user-agent", "")}
    taps.append(tap)
    failure = await apply_chaos()
    if failure is not None:
        tap.update({"status": failure.status_code, "chaos": chaos["mode"] if chaos["mode"] != "none" else "injected"})
        return failure

    messages = body.get("messages") or []
    tools = body.get("tools") or []
    out = generate(model, messages, tools)

    prompt_tokens = sum(est_tokens(ctext(m.get("content"))) + 4 for m in messages)
    finish = "tool_calls" if out.get("tool_calls") else "stop"
    content = out.get("content")
    max_tokens = body.get("max_tokens") or body.get("max_completion_tokens")
    if content and max_tokens and est_tokens(content) > int(max_tokens):
        content = content[: int(max_tokens) * 4]
        finish = "length"
    completion_tokens = est_tokens(content or json.dumps(out.get("tool_calls") or ""))

    stats["requests"] += 1
    stats["tokens_in"] += prompt_tokens
    stats["tokens_out"] += completion_tokens
    stats["by_model"][model] = stats["by_model"].get(model, 0) + 1
    stats["last_at"] = time.time()

    msg = {"role": "assistant", "content": content}
    if out.get("tool_calls"):
        msg["tool_calls"] = out["tool_calls"]
    tap.update({"status": 200, "response": {"content": (content or "")[:3000], "tool_calls": out.get("tool_calls"), "finish_reason": finish},
                "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}})
    cid = "chatcmpl-" + uuid.uuid4().hex[:20]
    created = int(time.time())

    if body.get("stream"):
        async def gen():
            base = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model}
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}) + "\n\n"
            if msg.get("tool_calls"):
                tc = [{**c, "index": i} for i, c in enumerate(msg["tool_calls"])]
                yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"tool_calls": tc}, "finish_reason": None}]}) + "\n\n"
            else:
                for piece in re.findall(r"\S+\s*", content or ""):
                    yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}) + "\n\n"
                    await asyncio.sleep(0.005)
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                                         "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                                                   "total_tokens": prompt_tokens + completion_tokens}}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    return {
        "id": cid,
        "object": "chat.completion",
        "created": created,
        "model": model,
        "system_fingerprint": f"lab-{NODE}",
        "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                  "total_tokens": prompt_tokens + completion_tokens},
    }
