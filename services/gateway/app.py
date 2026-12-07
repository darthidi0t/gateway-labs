"""
Gateway Labs - Quilr LLM Gateway *simulator*.

Implements the Quilr LLM Gateway control semantics (as documented at
https://docs.quilrai.dev/llm-gateway) against local mock models so every
control can be exercised offline and inspected stage by stage:

  identity (agent id) -> agent access -> routing (topic / alias / weighted)
  -> model allowlist -> rate & token limits -> per-agent quotas
  -> tool controls (request) -> guardian task adherence -> compaction
  -> input token guards -> upstream w/ failover -> tool controls (response)
  -> guardian coding helpers -> hallucination check -> accounting

Error codes, response headers and config field names follow the Quilr docs.
Every request produces a trace (GET /admin/traces/{request_id}).
"""
import asyncio
import copy
import fnmatch
import hashlib
import json
import os
import random
import re
import time
import uuid
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

LAB_KEYS = {k.strip() for k in os.getenv("LAB_API_KEYS", "sk-quilr-lab-local").split(",") if k.strip()}
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "lab-admin")
MODEL_API_KEY = os.getenv("MODEL_API_KEY", "")
CONFIG_PATH = os.getenv("CONFIG_PATH", "/data/config.json")
DEFAULT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "default_config.json")
HELP_URL = "https://docs.quilrai.dev/llm-gateway"

app = FastAPI(title="Gateway Labs - Quilr gateway simulator")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"], expose_headers=["*"])
http = httpx.AsyncClient()


# =================================================================== config
def load_default() -> dict:
    with open(DEFAULT_PATH) as f:
        return json.load(f)


def load_config() -> dict:
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH) as f:
                return json.load(f)
    except Exception:
        pass
    return load_default()


def save_config():
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(CONFIG, f, indent=2)
    except Exception:
        pass


CONFIG = load_config()

# ==================================================================== state
windows: dict = defaultdict(deque)            # key -> deque[(ts, amount)]
weighted_counts: dict = defaultdict(Counter)  # route_id -> member -> count
pins: dict = {}                               # (conv_key, route_id) -> (target, ts)
summaries: dict = {}                          # cache_key -> (summary, ts)
traces: deque = deque(maxlen=300)
traces_by_id: dict = {}
counters = {"requests": 0, "blocked": 0, "by_code": Counter(), "by_model": Counter(),
            "by_agent": Counter(), "by_route": Counter(), "tokens_in": 0, "tokens_out": 0, "spend_usd": 0.0}
ACTIVE = {"n": 0}

UNIT_SECS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000, "year": 31536000}


def reset_state():
    windows.clear()
    weighted_counts.clear()
    pins.clear()
    summaries.clear()
    counters.update({"requests": 0, "blocked": 0, "by_code": Counter(), "by_model": Counter(),
                     "by_agent": Counter(), "by_route": Counter(), "tokens_in": 0, "tokens_out": 0, "spend_usd": 0.0})


def w_prune(key, secs):
    dq = windows[key]
    if secs:
        cutoff = time.time() - secs
        while dq and dq[0][0] < cutoff:
            dq.popleft()
    return dq


def w_sum(key, secs) -> float:
    return sum(a for _, a in w_prune(key, secs))


def w_add(key, amount):
    windows[key].append((time.time(), amount))


def w_reset_in(key, secs) -> int:
    if not secs:
        return 0
    dq = w_prune(key, secs)
    return max(1, int(dq[0][0] + secs - time.time()) + 1) if dq else secs


# ================================================================== helpers
class GatewayError(Exception):
    def __init__(self, status, code, message, etype="policy_error", stage=None, headers=None, extra=None, source="gateway"):
        super().__init__(message)
        self.status, self.code, self.message, self.etype = status, code, message, etype
        self.stage, self.headers, self.extra, self.source = stage, headers or {}, extra or {}, source


class Trace:
    def __init__(self, rid, endpoint):
        self.rid, self.endpoint, self.t0 = rid, endpoint, time.time()
        self.stages, self.meta = [], {}

    def add(self, stage, status, detail, data=None):
        self.stages.append({"stage": stage, "status": status, "detail": detail, "data": data or {},
                            "t_ms": round((time.time() - self.t0) * 1000, 1)})

    def to_dict(self):
        return {"request_id": self.rid, "endpoint": self.endpoint, "ts": self.t0,
                "duration_ms": round((time.time() - self.t0) * 1000, 1), "stages": self.stages, "meta": self.meta}


def store_trace(tr: Trace):
    d = tr.to_dict()
    traces.append(d)
    traces_by_id[tr.rid] = d
    if len(traces_by_id) > 400:
        for k in list(traces_by_id)[:100]:
            traces_by_id.pop(k, None)


def ctext(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join((p.get("text") or "") if isinstance(p, dict) else str(p) for p in content)
    return str(content)


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def msgs_tokens(messages) -> int:
    return sum(est_tokens(ctext(m.get("content"))) + 4 for m in messages or [])


STOP = set("""a an the and or of to in on for with is are was were be been being it this that these those i you we they he she
my our your me us at by from as about into can could would should will just please do does did have has had not no yes what which
who how why when where there here so if then than too very also any some all more most such only own same other its im hi hello
thanks thank get got want need like make give tell let know think really much many way well still even back over out up down""".split())


def stem(w: str) -> str:
    for suf in ("ing", "ed", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)]
            break
    return w[:5]


def kw(text: str) -> set:
    return {stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in STOP}


def last_user_text(messages) -> str:
    for m in reversed(messages or []):
        if m.get("role") == "user":
            return ctext(m.get("content"))
    return ""


def fn_any(value: str, patterns) -> bool:
    v = (value or "").lower()
    return any(fnmatch.fnmatch(v, str(p).lower()) for p in patterns or [])


def provider_by_label(cfg, label):
    return next((p for p in cfg["providers"] if p["label"] == label), None)


def providers_for(cfg, model):
    return [p for p in cfg["providers"] if model in p.get("models", [])]


def all_models(cfg):
    out, seen = [], set()
    for p in cfg["providers"]:
        for m in p.get("models", []):
            if m not in seen:
                seen.add(m)
                out.append({"id": m, "provider_type": p["type"], "provider_label": p["label"]})
    return out


def auth_key(request: Request):
    h = request.headers
    auth = h.get("authorization")
    if auth is not None:
        if not auth.lower().startswith("bearer ") or not auth[7:].strip():
            raise GatewayError(401, "invalid_api_key", "Malformed Authorization header", "authentication_error", "auth")
        return auth[7:].strip()
    for name in ("x-api-key", "api-key", "x-goog-api-key", "apikey", "ocp-apim-subscription-key", "x-apikey"):
        if h.get(name):
            return h.get(name)
    return None


def check_auth(request: Request, tr: Trace):
    key = auth_key(request)
    if not key:
        raise GatewayError(401, "missing_api_key", "No API key supplied", "authentication_error", "auth")
    if key not in LAB_KEYS:
        raise GatewayError(401, "invalid_api_key", "API key is not valid for this gateway", "authentication_error", "auth")
    tr.add("auth", "pass", f"API key accepted ({key[:12]}...)")


def identify_agent(request: Request, body: dict) -> dict:
    h = request.headers
    md = body.get("metadata") or {}
    aid, family, source, key = None, "custom", None, None
    if h.get("x-quilr-agent-id"):
        aid, source = h["x-quilr-agent-id"], "x-quilr-agent-id"
    elif md.get("agent_id"):
        aid, source = md["agent_id"], "metadata.agent_id"
    else:
        m = re.search(r"(?:^|,)\s*(?:gen_ai\.)?agent\.id=([^,;]+)", h.get("baggage", ""))
        if m:
            aid, source = m.group(1).strip(), "baggage"
        elif h.get("x-agent-id"):
            aid, source = h["x-agent-id"], "x-agent-id"
        elif h.get("x-litellm-agent-id"):
            aid, family, source = h["x-litellm-agent-id"], "litellm", "x-litellm-agent-id"
        elif h.get("x-claude-code-agent-id"):
            key, family, source = "claude_code/subagent", "claude_code", "x-claude-code-agent-id"
        elif h.get("x-openai-subagent"):
            key, family, source = "codex/subagent", "codex", "x-openai-subagent"
        else:
            ua = h.get("user-agent", "").lower()
            if "claude-cli" in ua or "claude-code" in ua:
                key, family, source = "claude_code/~cli", "claude_code", "user-agent"
    if aid and aid.strip().lower() == "ephemeral":
        aid = None
    if aid:
        key = f"{family}/{aid}"
    presence = "agent" if aid else ("family_only" if key else "none")
    return {"key": key, "id": aid, "family": family if key else None,
            "name": h.get("x-quilr-agent-name") or md.get("agent_name"),
            "run_id": h.get("x-quilr-agent-run-id") or md.get("agent_run_id"),
            "presence": presence, "source": source}


def conversation_key(request: Request, body: dict, agent: dict) -> tuple:
    h = request.headers
    md = body.get("metadata") or {}
    if body.get("previous_response_id"):
        return body["previous_response_id"], "previous_response_id"
    for name in ("x-conversation-id", "conversation-id", "conversation_id"):
        if h.get(name):
            return h[name], name
    if md.get("conversation_id"):
        return md["conversation_id"], "metadata.conversation_id"
    if body.get("prompt_cache_key"):
        return body["prompt_cache_key"], "prompt_cache_key"
    msgs = body.get("messages") or []
    sys_t = " ".join(ctext(m.get("content")) for m in msgs if m.get("role") in ("system", "developer"))
    first_u = next((ctext(m.get("content")) for m in msgs if m.get("role") == "user"), "")
    raw = f"{agent.get('key')}|{json.dumps(body.get('tools') or [], sort_keys=True)}|{sys_t}|{first_u}"
    return "h_" + hashlib.sha256(raw.encode()).hexdigest()[:16], "hash(identity, tools, system, first user message)"


def error_response(e: GatewayError, rid: str) -> JSONResponse:
    err = {"message": e.message, "type": e.etype, "code": e.code, "source": e.source,
           "help_url": f"{HELP_URL}/api-reference/inference-api"}
    err.update(e.extra)
    headers = {"X-Quilr-Request-ID": rid, "X-Quilr-Error-Source": e.source, "X-Quilr-Error-Code": e.code,
               "Link": f'<{HELP_URL}>; rel="help"'}
    headers.update({k: str(v) for k, v in e.headers.items()})
    return JSONResponse({"error": err}, status_code=e.status, headers=headers)


# ================================================================== routing
def topic_score(desc: str, text: str):
    hits = kw(desc) & kw(text)
    return min(1.0, len(hits) / 2), sorted(hits)


def resolve_route(cfg, requested: str, text: str):
    rcfg = cfg.get("routing") or {}
    thr = float(rcfg.get("topic_threshold", 0.5))
    evals, observed = [], []
    for r in sorted(rcfg.get("routes") or [], key=lambda r: r.get("rank", 5000)):
        mode = r.get("mode", "active")
        if mode == "disabled":
            continue
        rm = (r.get("match") or {}).get("requested_models") or []
        if rm and not fn_any(requested, rm):
            continue
        ev = {"route": r.get("id"), "rank": r.get("rank"), "mode": mode, "description": r.get("description", "")}
        topics = (r.get("conditions") or {}).get("topics") or []
        if topics:
            scored = [(t, *topic_score(t, text)) for t in topics[:8]]
            best = max(scored, key=lambda x: x[1])
            ev.update({"kind": "topic", "topic": best[0], "score": best[1], "hits": best[2], "threshold": thr,
                       "matched": best[1] >= thr})
            evals.append(ev)
            if best[1] < thr:
                continue
        else:
            ev.update({"kind": "alias" if rm and "auto" not in rm else "match", "matched": True})
            evals.append(ev)
        if mode == "observe":
            ev["observed_only"] = True
            observed.append(r.get("id"))
            continue
        return r, evals, observed
    return None, evals, observed


def route_targets(route: dict, conv_key: str):
    dest = route.get("destination") or {}
    per_conv = (route.get("session") or {}).get("route_decision", "per_conversation") == "per_conversation"
    pin = pins.get((conv_key, route["id"])) if per_conv else None
    pinned = False
    if dest.get("type") == "weighted":
        members = dest.get("members") or []
        mkey = lambda m: f"{m['provider_label']}:{m['model']}"
        chosen = None
        if pin:
            chosen = next((m for m in members if mkey(m) == mkey(pin[0])), None)
            pinned = chosen is not None
        if not chosen:
            counts = weighted_counts[route["id"]]
            total = sum(counts.values())
            wsum = sum(m.get("weight", 0) for m in members) or 1
            chosen = max(members, key=lambda m: m.get("weight", 0) / wsum - (counts[mkey(m)] / total if total else 0))
        rest = sorted([m for m in members if m is not chosen], key=lambda m: -m.get("weight", 0))
        targets = [chosen] + rest
    else:
        targets = list(dest.get("targets") or [])
        if pin:
            for i, t in enumerate(targets):
                if t["provider_label"] == pin[0]["provider_label"] and t["model"] == pin[0]["model"]:
                    targets.insert(0, targets.pop(i))
                    pinned = True
                    break
    return [{"provider_label": t["provider_label"], "model": t["model"]} for t in targets], pinned


# =================================================================== quotas
def quota_applies(q, agent) -> bool:
    scope = q.get("scope") or {}
    keys, fams = scope.get("agent_keys") or [], scope.get("agent_families") or []
    if keys or fams:
        return bool(agent.get("key")) and (fn_any(agent["key"], keys) or agent.get("family") in fams)
    return True


def quota_group(q, ctx):
    parts = []
    for g in q.get("group_by") or []:
        val = {"agent.key": ctx["agent"].get("key"), "agent.family": ctx["agent"].get("family"),
               "agent.run_id": ctx["agent"].get("run_id"), "user.email": ctx.get("user_email"),
               "application.key": "lab-app"}.get(g)
        if val is None:
            return None
        parts.append(f"{g}={val}")
    return "|".join(parts) or "shared"


def quota_window(q, group):
    w = q.get("window") or {"kind": "calendar", "unit": "month"}
    kind, unit = w.get("kind", "calendar"), w.get("unit", "month")
    base = f"quota:{q['id']}:{group}"
    if kind == "rolling":
        return base, UNIT_SECS.get(unit, 60), f"rolling {unit}"
    if kind == "lifetime":
        return base, None, "lifetime"
    now = datetime.now(timezone.utc)
    period = {"minute": now.strftime("%Y%m%d%H%M"), "hour": now.strftime("%Y%m%d%H"), "day": now.strftime("%Y%m%d"),
              "week": now.strftime("%G-W%V"), "month": now.strftime("%Y%m"), "year": now.strftime("%Y")}.get(unit, now.strftime("%Y%m"))
    return f"{base}:{period}", None, f"calendar {unit}"


def all_quotas(cfg):
    return list((cfg.get("agents") or {}).get("quotas") or []) + list((cfg.get("limits") or {}).get("quotas") or [])


def quota_admission(cfg, ctx, tr: Trace):
    applied, report = [], []
    for q in all_quotas(cfg):
        if not quota_applies(q, ctx["agent"]):
            continue
        group = quota_group(q, ctx)
        if group is None:
            if q.get("missing_id") == "refuse":
                tr.add("quotas", "block", f"Quota '{q['id']}' refuses requests that have no agent id")
                raise GatewayError(429, "quota_exceeded", f"Quota '{q.get('label', q['id'])}' refuses requests that have no agent id",
                                   "rate_limit_error", "quotas",
                                   {"X-Quilr-Quota-Id": q["id"], "X-Quilr-Quota-Blocked-By": f"quota:{q['id']}", "X-Should-Retry": "false"},
                                   {"quota": {"id": q["id"], "reason": "missing_agent_id"}, "blocked_by": f"quota:{q['id']}"})
            report.append({"id": q["id"], "status": "not counted (no agent id)"})
            continue
        key, secs, wdesc = quota_window(q, group)
        used = w_sum(key, secs)
        limit = float(q.get("limit", 0))
        metric = q.get("metric", "requests")
        over = (used + 1 > limit) if metric == "requests" else (used >= limit)
        if over:
            reset = w_reset_in(key, secs) if secs else 0
            hdr = {"X-Quilr-Quota-Id": q["id"], "X-Quilr-Quota-Blocked-By": f"quota:{q['id']}",
                   "X-RateLimit-Limit": int(limit) if limit == int(limit) else limit, "X-RateLimit-Remaining": 0,
                   "X-Quilr-Quota-Remaining": 0, "X-Quilr-Quota-Scope": "node",
                   "X-Should-Retry": "false" if not secs else "true"}
            if reset:
                hdr["Retry-After"] = reset
                hdr["X-RateLimit-Reset"] = reset
            unit_word = {"requests": "requests", "spend_usd": "USD"}.get(metric, metric.replace("_", " "))
            msg = f"{'Request' if metric == 'requests' else 'Usage'} limit '{q.get('label', q['id'])}' ({wdesc}) reached ({limit:g} {unit_word})"
            tr.add("quotas", "block", msg, {"quota": q["id"], "group": group, "used": round(used, 4), "limit": limit})
            raise GatewayError(429, "quota_exceeded", msg, "rate_limit_error", "quotas", hdr,
                               {"quota": {"id": q["id"], "metric": metric, "limit": limit, "used": round(used, 4), "window": wdesc,
                                          "group": group}, "blocked_by": f"quota:{q['id']}"})
        if metric == "requests":
            w_add(key, 1)
            used += 1
        remaining = max(0.0, limit - used)
        pct = round(100 * used / limit) if limit else 0
        applied.append({"q": q, "key": key, "secs": secs, "metric": metric})
        report.append({"id": q["id"], "group": group, "metric": metric, "used": round(used, 4), "limit": limit,
                       "remaining": round(remaining, 4), "pct": pct, "window": wdesc})
    if report:
        warn = [r for r in report if isinstance(r.get("pct"), int) and r["pct"] >= 80]
        tr.add("quotas", "warn" if warn else "pass",
               f"{len(applied)} quota(s) apply" + (f"; {len(warn)} above 80%" if warn else ""), {"quotas": report})
        rem = [r for r in report if "remaining" in r]
        if rem:
            tightest = min(rem, key=lambda r: r["remaining"] / (r["limit"] or 1))
            ctx["resp_headers"]["X-Quilr-Quota-Remaining"] = f"{tightest['remaining']:g}"
            ctx["resp_headers"]["X-Quilr-Quota-Scope"] = "node"
            if tightest["pct"] >= 80:
                ctx["resp_headers"]["X-Quilr-Quota-Warning"] = f"id={tightest['id']}; pct={tightest['pct']}"
    else:
        tr.add("quotas", "skip", "No budget or quota applies to this request")
    return applied


# =================================================================== limits
def check_admission_limits(cfg, ctx, tr: Trace):
    lim = cfg.get("limits") or {}
    body = ctx["body"]
    notes = []
    req_max = body.get("max_tokens") or body.get("max_completion_tokens")
    mt = lim.get("max_tokens_per_request")
    if mt and req_max and int(req_max) > int(mt):
        tr.add("limits", "block", f"max_tokens {req_max} exceeds Max tokens per request ({mt})")
        raise GatewayError(400, "max_tokens_exceeded", f"Requested max_tokens ({req_max}) exceeds the limit of {mt} tokens per request",
                           "invalid_request_error", "limits")
    policies = []
    for unit, secs in (("minute", 60), ("hour", 3600), ("day", 86400)):
        limit = lim.get(f"requests_per_{unit}")
        if not limit:
            continue
        key = f"app:req:{unit}"
        used = w_sum(key, secs)
        policies.append(f'"requests-{unit}";q={limit};w={secs}')
        if used + 1 > limit:
            reset = w_reset_in(key, secs)
            tr.add("limits", "block", f"Application rate limit reached: {limit} requests per {unit}")
            raise GatewayError(429, "rate_limit_exceeded", f"Rate limit of {limit} requests per {unit} exceeded", "rate_limit_error", "limits",
                               {"X-RateLimit-Limit": limit, "X-RateLimit-Remaining": 0, "X-RateLimit-Reset": reset, "Retry-After": reset,
                                "RateLimit-Policy": policies[-1], "RateLimit": f'"requests-{unit}";r=0;t={reset}', "X-Should-Retry": "true"})
        notes.append({"window": f"requests/{unit}", "used": used + 1, "limit": limit})
        ctx["resp_headers"]["RateLimit-Policy"] = f'"requests-{unit}";q={limit};w={secs}'
        ctx["resp_headers"]["RateLimit"] = f'"requests-{unit}";r={int(limit - used - 1)};t={w_reset_in(key, secs) if used else secs}'
    out_lim = lim.get("output_tokens_per_minute")
    if out_lim:
        used = w_sum("app:out:minute", 60)
        if used >= out_lim:
            reset = w_reset_in("app:out:minute", 60)
            tr.add("limits", "block", f"Output token limit per minute ({out_lim}) exhausted")
            raise GatewayError(429, "output_token_limit_exceeded", f"Output token limit of {out_lim} per minute exceeded", "rate_limit_error",
                               "limits", {"Retry-After": reset, "X-RateLimit-Limit": out_lim, "X-RateLimit-Remaining": 0, "X-RateLimit-Reset": reset})
        notes.append({"window": "output tokens/minute", "used": used, "limit": out_lim})
    conc = lim.get("concurrency")
    if conc and ACTIVE["n"] > conc:
        tr.add("limits", "block", f"Concurrency limit ({conc}) exceeded")
        raise GatewayError(429, "concurrency_limit_exceeded", f"More than {conc} concurrent requests", "rate_limit_error", "limits",
                           {"Retry-After": 1})
    for unit, secs in (("minute", 60), ("hour", 3600), ("day", 86400)):
        if lim.get(f"requests_per_{unit}"):
            w_add(f"app:req:{unit}", 1)
    ctx["limit_notes"] = notes


def check_input_limits(cfg, ctx, tr: Trace):
    lim = cfg.get("limits") or {}
    tokens = msgs_tokens(ctx["upstream_messages"])
    notes = list(ctx.get("limit_notes") or [])
    mi = lim.get("max_input_tokens_per_request")
    if mi and tokens > mi:
        tr.add("limits", "block", f"Input of ~{tokens} tokens exceeds the per-request limit ({mi})")
        raise GatewayError(400, "request_tokens_per_request_exceeded", f"Request has ~{tokens} input tokens; the limit is {mi} per request",
                           "invalid_request_error", "limits", {"X-Quilr-Token-Count-Source": "estimate"})
    il = lim.get("input_tokens_per_minute")
    if il:
        used = w_sum("app:in:minute", 60)
        if used + tokens > il:
            reset = w_reset_in("app:in:minute", 60)
            tr.add("limits", "block", f"Input token limit per minute ({il}) would be exceeded ({int(used)} used + {tokens})")
            raise GatewayError(429, "input_token_limit_exceeded", f"Input token limit of {il} per minute exceeded", "rate_limit_error", "limits",
                               {"Retry-After": reset, "X-RateLimit-Limit": il, "X-RateLimit-Remaining": max(0, int(il - used)),
                                "X-RateLimit-Reset": reset, "X-Quilr-Token-Count-Source": "estimate"})
        notes.append({"window": "input tokens/minute", "used": int(used + tokens), "limit": il})
    tr.add("limits", "pass", f"Within limits (~{tokens} input tokens)", {"windows": notes, "input_tokens": tokens,
                                                                          "limits": {k: v for k, v in lim.items() if k != "quotas"}})


# ============================================================ tool controls
def get_path(obj, path: str):
    cur = obj
    for part in [p for p in path.strip().lstrip(".").split(".") if p]:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None, False
    return cur, True


def eval_cond(c, args) -> bool:
    val, exists = get_path(args, c.get("path", ""))
    op = c.get("op", "is")
    target = c.get("value")
    sval = "" if val is None else (json.dumps(val) if isinstance(val, (dict, list)) else str(val)).lower()
    st = "" if target is None else str(target).lower()
    if op == "exists":
        return exists
    if op == "is_empty":
        return (not exists) or val in (None, "", [], {})
    if not exists:
        return op == "is_not"
    if op == "is":
        return sval == st
    if op == "is_not":
        return sval != st
    if op == "one_of":
        opts = target if isinstance(target, list) else str(target).split(",")
        return sval in [str(o).strip().lower() for o in opts]
    if op == "contains":
        return st in sval
    if op == "starts_with":
        return sval.startswith(st)
    if op == "ends_with":
        return sval.endswith(st)
    if op == "matches":
        return fnmatch.fnmatch(sval, st)
    return False


def eval_tool_call(cfg, name, args, ttype="function"):
    tc = cfg.get("tool_controls") or {}
    traits = set((tc.get("tool_traits") or {}).get(name, []))
    for rule in sorted(tc.get("rules") or [], key=lambda r: -r.get("priority", 0)):
        if not rule.get("enabled", True):
            continue
        if not fn_any(name, rule.get("tools") or ["*"]):
            continue
        if rule.get("tool_type") and not fn_any(ttype, [rule["tool_type"]]):
            continue
        rt = rule.get("traits") or []
        if rt:
            m = [t in traits for t in rt]
            if not (all(m) if rule.get("traits_match") == "all" else any(m)):
                continue
        conds = rule.get("arguments") or []
        if conds:
            res = [eval_cond(c, args if isinstance(args, dict) else {}) for c in conds]
            if not (any(res) if rule.get("arguments_match") == "any" else all(res)):
                continue
        return rule.get("decision", "deny"), rule, sorted(traits)
    return tc.get("default_decision", "allow"), None, sorted(traits)


def check_tool_calls(cfg, calls, tr: Trace, stage: str, side: str):
    if not calls:
        tr.add(stage, "skip", f"No tool calls in the {side}")
        return
    decisions = []
    denied = None
    for c in calls:
        fn = c.get("function") or {}
        name = fn.get("name", "")
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except Exception:
            args = {}
        decision, rule, traits = eval_tool_call(cfg, name, args, c.get("type", "function"))
        d = {"tool": name, "arguments": args, "traits": traits, "decision": decision,
             "rule": rule.get("id") if rule else "(default)", "severity": rule.get("severity") if rule else None}
        decisions.append(d)
        if decision == "deny" and not denied:
            denied = d
    if denied:
        tr.add(stage, "block", f"Tool call '{denied['tool']}' denied by rule '{denied['rule']}' - whole request rejected", {"calls": decisions})
        raise GatewayError(403, "policy_tool_access_denied",
                           f"Tool call '{denied['tool']}' is denied by LLM Gateway policy (rule {denied['rule']})", "policy_error", stage,
                           extra={"tool": denied["tool"], "rule": denied["rule"]})
    tr.add(stage, "pass", f"{len(decisions)} tool call(s) allowed", {"calls": decisions})


# ================================================================= guardian
DEP_INTENT = re.compile(r"requirements\.txt|package\.json|dependenc|pip install|npm install|pyproject|cargo\.toml|go\.mod", re.I)
SENSITIVITY = {"low": 0.1, "medium": 0.2, "high": 0.34}

VULN_DB = {
    ("PyPI", "requests"): ("2.31.0", "CVE-2023-32681", "Proxy-Authorization header leaked on redirect"),
    ("PyPI", "flask"): ("2.2.5", "CVE-2023-30861", "Session cookie may be cached and disclosed"),
    ("PyPI", "pyyaml"): ("5.4", "CVE-2020-14343", "Arbitrary code execution via full_load"),
    ("PyPI", "jinja2"): ("2.11.3", "CVE-2020-28493", "ReDoS in urlize filter"),
    ("PyPI", "urllib3"): ("1.24.2", "CVE-2019-11324", "Certificate verification bypass"),
    ("npm", "lodash"): ("4.17.12", "CVE-2019-10744", "Prototype pollution in defaultsDeep"),
    ("npm", "minimist"): ("1.2.6", "CVE-2021-44906", "Prototype pollution"),
    ("npm", "express"): ("4.19.2", "CVE-2024-29041", "Open redirect in malformed URLs"),
    ("npm", "axios"): ("0.21.1", "CVE-2020-28168", "SSRF via redirect to localhost"),
}
LATEST = {"requests": "2.32.3", "flask": "3.1.0", "pyyaml": "6.0.2", "jinja2": "3.1.4", "urllib3": "2.2.3",
          "lodash": "4.17.21", "minimist": "1.2.8", "express": "4.21.2", "axios": "1.7.9"}


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def parse_deps(text: str):
    deps = []
    for name, ver in re.findall(r"(?m)^\s*(?:pip install\s+)?([A-Za-z0-9_.\-]+)==([0-9][\w.\-]*)", text):
        deps.append(("PyPI", name.lower(), ver))
    for name, ver in re.findall(r'"([@\w./\-]+)"\s*:\s*"[\^~]?(\d+\.\d+\.\d+)"', text):
        if name not in ("version", "name"):
            deps.append(("npm", name.lower(), ver))
    return deps


async def osv_lookup(eco, name, ver):
    try:
        r = await http.post("https://api.osv.dev/v1/query", json={"package": {"name": name, "ecosystem": eco}, "version": ver}, timeout=3)
        vulns = r.json().get("vulns") or []
        if vulns:
            v = vulns[0]
            return (None, v.get("id"), (v.get("summary") or "")[:120])
        return ("ok", None, None)
    except Exception:
        return None  # fail open -> local DB


async def scan_deps(text: str, use_live: bool):
    findings, suggestions = [], []
    for eco, name, ver in parse_deps(text):
        hit = None
        if use_live:
            res = await osv_lookup(eco, name, ver)
            if res and res[0] is None:
                hit = {"package": name, "version": ver, "ecosystem": eco, "advisory": res[1], "summary": res[2], "source": "osv.dev"}
            elif res is None:
                use_live = False  # fail open, fall back to local DB
        if not hit and not use_live:
            db = VULN_DB.get((eco, name))
            if db and vtuple(ver) < vtuple(db[0]):
                hit = {"package": name, "version": ver, "ecosystem": eco, "advisory": db[1], "summary": db[2],
                       "fixed_in": db[0], "source": "lab advisory DB"}
        if hit:
            findings.append(hit)
        latest = LATEST.get(name)
        if latest and vtuple(ver) < vtuple(latest):
            suggestions.append({"package": name, "pinned": ver, "latest": latest})
    return findings, suggestions


def adherence_score(purpose: str, text: str):
    t = kw(text)
    if not t:
        return 1.0, []
    hits = t & kw(purpose)
    return round(len(hits) / min(len(t), 5), 2), sorted(hits)


def guardian_request(cfg, ctx, tr: Trace):
    g = cfg.get("guardian_agent") or {}
    if not g.get("enabled"):
        tr.add("guardian", "skip", "Guardian agent is off")
        return
    text = last_user_text(ctx["body"].get("messages"))
    notes = []
    ta = g.get("task_adherence") or {}
    scope_keys = (g.get("scope") or {}).get("agent_keys") or ["*"]
    in_scope = any(fnmatch.fnmatch((ctx["agent"].get("key") or "").lower(), k.lower()) for k in scope_keys)
    status, detail, data = "pass", "On task", {}
    if ta.get("enabled") and in_scope:
        purpose = f"{g.get('agent_purpose', '')} {g.get('guardian_prompt', '')}"
        score, hits = adherence_score(purpose, text)
        thr = SENSITIVITY.get(ta.get("sensitivity", "medium"), 0.2)
        data = {"adherence_score": score, "threshold": thr, "sensitivity": ta.get("sensitivity", "medium"), "matched_terms": hits,
                "action": ta.get("action", "nudge"), "finding": None}
        if score < thr:
            data["finding"] = "guardian_task_adherence"
            if ta.get("action") == "block":
                tr.add("guardian", "block", f"Off-task request (adherence {score} < {thr}) - blocked before the model call", data)
                ctx["resp_headers"]["X-Quilr-Guardian"] = "blocked"
                raise GatewayError(400, "guardian_task_adherence_blocked",
                                   "The request is outside this agent's purpose and was blocked by the Guardian agent",
                                   "content_policy_violation", "guardian")
            nudge = (f"Guardian: The user's latest request appears to be outside this agent's purpose and should be declined politely.\n"
                     f"Purpose: {g.get('agent_purpose', '').strip()}\n"
                     f"Boundary: {g.get('guardian_prompt', '').strip()}\n"
                     "Steer the user back to supported topics.")
            ctx["upstream_messages"] = [{"role": "system", "content": nudge}] + ctx["upstream_messages"]
            ctx["resp_headers"]["X-Quilr-Guardian"] = "nudged"
            status, detail = "warn", f"Off-task (adherence {score} < {thr}) - nudge instruction injected upstream"
            data["injected_instruction"] = nudge
        else:
            detail = f"On task (adherence {score} >= {thr})"
    elif ta.get("enabled"):
        detail = "Task adherence not scoped to this agent"
        status = "skip"
    ch = g.get("coding_helpers") or {}
    if ch.get("enabled") and DEP_INTENT.search(text or ""):
        ctx["upstream_messages"] = [{"role": "system", "content": "Guardian: when you write dependency manifests, pin versions without known vulnerabilities."}] + ctx["upstream_messages"]
        notes.append("dependency intent detected - safety instruction added")
        ctx["dep_intent"] = True
    if notes:
        data["coding_helpers"] = notes
        detail += "; " + "; ".join(notes)
    tr.add("guardian", status, detail, data)


async def guardian_response(cfg, ctx, tr: Trace, call_again):
    g = cfg.get("guardian_agent") or {}
    ch = g.get("coding_helpers") or {}
    if not (g.get("enabled") and ch.get("enabled")):
        tr.add("deps", "skip", "Guardian coding helpers are off")
        return
    content = ctx["resp_content"] or ""
    if not parse_deps(content):
        tr.add("deps", "skip", "No dependency output in the response")
        return
    findings, suggestions = await scan_deps(content, ch.get("use_osv_live", False))
    data = {"findings": findings, "suggestions": suggestions if ch.get("latest_version_suggestions") else []}
    if findings and ch.get("dependency_security_check", True):
        if ctx["body"].get("stream"):
            data["note"] = "streaming: a non-streaming draft is checked first (simulated)"
        fix_list = ", ".join(f"{f['package']}=={f['version']} ({f['advisory']})" for f in findings)
        correction = {"role": "system", "content": f"Guardian correction: these pinned dependencies have known vulnerabilities: {fix_list}. "
                                                    "Rewrite the manifest using patched versions."}
        retry_msgs = ctx["upstream_messages"] + [{"role": "assistant", "content": content}, correction]
        new = await call_again(retry_msgs)
        new_content = ctx["resp_content"] = (new or {}).get("content") or content
        f2, s2 = await scan_deps(new_content, ch.get("use_osv_live", False))
        data["corrective_retry"] = {"before": findings, "after": f2}
        data["suggestions"] = s2 if ch.get("latest_version_suggestions") else []
        if f2:
            ctx["guardian_note"] = "\n\n> Guardian note: vulnerable dependencies remain: " + ", ".join(f"{f['package']}=={f['version']} ({f['advisory']})" for f in f2)
            ctx["resp_headers"]["X-Quilr-Guardian"] = "note"
            tr.add("deps", "warn", f"{len(f2)} vulnerable pin(s) remain after one corrective retry - Guardian note appended", data)
        else:
            ctx["resp_headers"]["X-Quilr-Guardian"] = "corrected"
            tr.add("deps", "warn", f"{len(findings)} vulnerable pin(s) found ({fix_list}); corrective retry produced a clean manifest", data)
    else:
        tr.add("deps", "pass", "No vulnerable dependencies found", data)
    sugg = data.get("suggestions") or []
    if sugg:
        ctx["guardian_note"] = (ctx.get("guardian_note") or "") + "\n\n> Guardian: newer versions available: " + \
            ", ".join(f"{s['package']} {s['latest']} (pinned {s['pinned']})" for s in sugg)


# ============================================================ hallucination
def hallucination_score(response: str, sources: str):
    text = re.sub(r"^\[[^\]]*\]\s*", "", response or "")
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    src_words = set(re.findall(r"[a-z0-9]+", sources.lower()))
    src_nums = set(re.findall(r"\d+(?:\.\d+)?", sources))
    claims = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        toks = re.findall(r"[A-Za-z][A-Za-z\-']+|\d+(?:\.\d+)?%?", sent)
        for i, t in enumerate(toks):
            if t[0].isdigit():
                claims.append(("number", t.rstrip("%")))
            elif i > 0 and t[0].isupper() and t.lower() not in STOP:
                claims.append(("entity", t.lower()))
    if not claims:
        return 0.0, [], 0
    unsupported = [c[1] for c in claims if (c[1] not in src_nums if c[0] == "number" else c[1] not in src_words)]
    return round(len(unsupported) / (len(claims) + 1), 2), unsupported, len(claims)


def hallucination_check(cfg, ctx, tr: Trace):
    h = cfg.get("hallucination") or {}
    if not h.get("enabled"):
        tr.add("hallucination", "skip", "Hallucination protection is off")
        return
    if ctx["body"].get("stream"):
        tr.add("hallucination", "skip", "Streaming responses are not checked (they cannot be blocked)")
        return
    if not ctx["resp_content"]:
        tr.add("hallucination", "skip", "No text content to score (tool calls only)")
        return
    sources = " ".join(ctext(m.get("content")) for m in ctx["body"].get("messages", []) + ctx["upstream_messages"]
                       if m.get("role") in ("system", "developer", "user", "tool"))
    score, unsupported, n = hallucination_score(ctx["resp_content"], sources)
    thr = float(h.get("threshold", 0.8))
    flagged = score >= thr
    data = {"score": score, "threshold": thr, "claims_checked": n, "unsupported_claims": unsupported[:15],
            "action": h.get("action", "monitor"), "risk_level": h.get("risk_level", "medium"), "severity": h.get("severity")}
    ctx["resp_headers"]["X-Quilr-Hallucination"] = f"score={score}; flagged={'true' if flagged else 'false'}; action={h.get('action', 'monitor')}"
    if flagged and h.get("action") == "block":
        tr.add("hallucination", "block", f"Hallucination score {score} >= {thr} - response replaced with refusal", data)
        raise GatewayError(400, "hallucination_blocked", "The response was blocked because it appears to contain unsupported claims",
                           "content_policy_violation", "hallucination", extra={"hallucination_score": score})
    if flagged:
        tr.add("hallucination", "warn", f"Hallucination score {score} >= {thr} - monitored (risk {h.get('risk_level', 'medium')})", data)
    else:
        tr.add("hallucination", "pass", f"Grounded (score {score} < {thr})", data)


# =============================================================== compaction
DEFAULT_SUMMARY_INSTR = ("Summarize the conversation so far for another assistant. Keep facts, decisions, open questions and user "
                         "preferences. Be concise.")


async def maybe_compact(cfg, ctx, tr: Trace):
    c = cfg.get("compaction") or {}
    msgs = ctx["upstream_messages"]
    body = ctx["body"]
    if not c.get("enabled"):
        tr.add("compaction", "skip", "Compaction is off")
        return
    if body.get("previous_response_id") or body.get("conversation"):
        tr.add("compaction", "skip", "Provider keeps state (previous_response_id / conversation) - history sent in full")
        return
    if body.get("context_management"):
        tr.add("compaction", "skip", "Client already compacts (context_management) - history sent in full")
        return
    user_idx = [i for i, m in enumerate(msgs) if m.get("role") == "user"]
    n_user, tokens = len(user_idx), msgs_tokens(msgs)
    mu, mt, keep = c.get("max_user_messages"), c.get("max_tokens"), int(c.get("keep_latest_user_turns", 5))
    trig = []
    if mu and n_user > mu:
        trig.append(f"{n_user} user messages > {mu}")
    if mt and tokens > mt:
        trig.append(f"~{tokens} tokens > {mt}")
    base = {"user_messages": n_user, "tokens": tokens, "max_user_messages": mu, "max_tokens": mt, "keep_latest_user_turns": keep}
    if not trig:
        tr.add("compaction", "skip", f"Below thresholds ({n_user} user msgs, ~{tokens} tokens)", base)
        return
    if n_user <= keep:
        tr.add("compaction", "skip", f"Triggered ({'; '.join(trig)}) but only {n_user} user turns (keep {keep})", base)
        return
    cut = user_idx[-keep]
    older = [m for m in msgs[:cut] if m.get("role") not in ("system", "developer")]
    sys_msgs = [m for m in msgs[:cut] if m.get("role") in ("system", "developer")]
    cache_key = ctx["conv_key"] + ":" + hashlib.sha256(json.dumps(older, sort_keys=True, default=str).encode()).hexdigest()[:16]
    cached = summaries.get(cache_key)
    status = "reused"
    if cached and time.time() - cached[1] < 86400:
        summary = cached[0]
        summary_usage = None
    else:
        status = "applied"
        transcript = "\n".join(f"{m.get('role')}: {ctext(m.get('content'))}" for m in older)
        instr = c.get("instructions") or "default"
        instr = DEFAULT_SUMMARY_INSTR if instr == "default" else instr
        sm = c.get("summary_model")
        provs = providers_for(cfg, sm)
        if not provs:
            tr.add("compaction", "warn", f"Summary model '{sm}' not available - history sent in full", base)
            return
        try:
            r = await http.post(provs[0]["base_url"] + "/chat/completions", timeout=60,
                                headers={"Authorization": f"Bearer {MODEL_API_KEY}"},
                                json={"model": sm, "max_tokens": c.get("max_summary_tokens", 2000),
                                      "messages": [{"role": "system", "content": instr}, {"role": "user", "content": transcript}]})
            r.raise_for_status()
            rj = r.json()
            summary = ctext(rj["choices"][0]["message"].get("content"))
            summary_usage = rj.get("usage")
            if summary_usage:
                w_add("app:in:minute", summary_usage.get("prompt_tokens", 0))
                w_add("app:out:minute", summary_usage.get("completion_tokens", 0))
        except Exception as e:
            tr.add("compaction", "warn", f"Summary call failed ({e.__class__.__name__}) - history sent in full (never blocks)", base)
            return
        summaries[cache_key] = (summary, time.time())
    kept = copy.deepcopy(msgs[cut:])
    first = kept[0]
    first["content"] = f"<conversation_summary>\n{summary}\n</conversation_summary>\n\n{ctext(first.get('content'))}"
    new = sys_msgs + kept
    after = msgs_tokens(new)
    ctx["upstream_messages"] = new
    ctx["resp_headers"]["X-Quilr-Compaction"] = status
    tr.add("compaction", "warn" if status == "applied" else "info",
           f"Compaction {status}: {len(older)} older messages summarised ({'; '.join(trig)}); ~{tokens} -> ~{after} tokens",
           {**base, "status": status, "tokens_after": after, "summarized_messages": len(older), "summary": summary,
            "summary_model": c.get("summary_model"), "summary_usage": summary_usage,
            "messages_before": msgs, "messages_after": new})


# ================================================================= upstream
def classify_failure(status):
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "server_error"
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "not_found"
    return "client_error"


async def call_upstream(cfg, ctx, targets, messages, tr: Trace, record=True):
    fo = (cfg.get("routing") or {}).get("failover") or {}
    candidates = list(targets)
    for fb in fo.get("fallbacks") or []:
        if not any(fb["model"] == t["model"] and fb["provider_label"] == t["provider_label"] for t in candidates):
            candidates.append({**fb, "_fallback": True})
    if not fo.get("enabled", True) or ctx.get("explicit_provider"):
        candidates = candidates[:1]
    max_attempts = max(1, min(3, int(fo.get("max_attempts", 3))))
    per_try = (fo.get("attempt_timeout_ms") or 300000) / 1000
    deadline = time.time() + (fo.get("total_timeout_ms") or 60000) / 1000
    on = set(fo.get("on") or ["timeout", "connection", "rate_limit", "server_error"])
    attempts, last = [], None
    body = {k: v for k, v in ctx["body"].items() if k not in ("provider", "provider_label", "metadata", "stream", "stream_options")}
    for i, t in enumerate(candidates[:max_attempts]):
        prov = provider_by_label(cfg, t["provider_label"])
        if not prov:
            attempts.append({"target": t, "result": "skipped", "reason": "unknown provider label"})
            continue
        payload = {**body, "model": t["model"], "messages": messages}
        t0 = time.time()
        klass, status, rbody = None, None, None
        try:
            r = await http.post(prov["base_url"] + "/chat/completions", json=payload,
                                headers={"Authorization": f"Bearer {MODEL_API_KEY}"},
                                timeout=max(0.5, min(per_try, deadline - time.time())))
            status = r.status_code
            try:
                rbody = r.json()
            except Exception:
                rbody = {"raw": r.text[:300]}
            if status == 200:
                attempts.append({"target": t, "result": "ok", "status": 200, "ms": round((time.time() - t0) * 1000)})
                kind = None
                if i > 0:
                    kind = "fallback" if t.get("_fallback") else "route"
                return rbody, t, attempts, kind
            klass = classify_failure(status)
        except httpx.TimeoutException:
            klass = "timeout"
        except httpx.TransportError:
            klass = "connection"
        attempts.append({"target": t, "result": "failed", "status": status, "class": klass, "ms": round((time.time() - t0) * 1000)})
        last = (status, klass, rbody)
        if klass not in on or time.time() > deadline:
            break
    if record:
        tr.add("upstream", "block", f"All {len(attempts)} attempt(s) failed", {"attempts": attempts})
    if not attempts or last is None:
        raise GatewayError(503, "all_targets_unavailable", "No target could be sent the request", "server_error", "upstream")
    status, klass, rbody = last
    code = {"rate_limit": "upstream_rate_limited", "timeout": "upstream_timeout", "auth": "upstream_unauthorized"}.get(klass, "upstream_error")
    raise GatewayError(status or 504, code, f"Upstream provider failed ({klass}) after {len(attempts)} attempt(s)",
                       "upstream_error", "upstream", {"X-Quilr-Attempts": len(attempts)},
                       {"attempts": len(attempts), "upstream": rbody}, source="upstream")


def sse_stream(resp: dict, headers: dict):
    async def gen():
        base = {"id": resp.get("id"), "object": "chat.completion.chunk", "created": resp.get("created"), "model": resp.get("model")}
        choice = (resp.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]}) + "\n\n"
        if msg.get("tool_calls"):
            tc = [{**c, "index": i} for i, c in enumerate(msg["tool_calls"])]
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"tool_calls": tc}, "finish_reason": None}]}) + "\n\n"
        for piece in re.findall(r"\S+\s*", msg.get("content") or ""):
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}]}) + "\n\n"
        yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": choice.get("finish_reason")}],
                                     "usage": resp.get("usage")}) + "\n\n"
        yield "data: [DONE]\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)


# ================================================================ pipeline
async def chat_pipeline(request: Request, tr: Trace):
    cfg = CONFIG
    check_auth(request, tr)
    try:
        body = await request.json()
    except Exception:
        raise GatewayError(400, "invalid_json", "Request body is not valid JSON", "invalid_request_error", "auth")
    if not body.get("model"):
        raise GatewayError(400, "missing_required_parameter", "'model' is required", "invalid_request_error", "auth")
    if not isinstance(body.get("messages"), list) or not body["messages"]:
        raise GatewayError(400, "missing_required_parameter", "'messages' is required", "invalid_request_error", "auth")

    agent = identify_agent(request, body)
    conv_key, conv_src = conversation_key(request, body, agent)
    ctx = {"body": body, "agent": agent, "conv_key": conv_key, "resp_headers": {}, "user_email": request.headers.get("x-user-email"),
           "upstream_messages": copy.deepcopy(body["messages"]), "resp_content": None}
    tr.meta.update({"requested_model": body["model"], "agent": agent.get("key"), "conversation": conv_key, "stream": bool(body.get("stream")),
                    "tools": [t.get("function", {}).get("name") for t in body.get("tools") or []]})
    counters["requests"] += 1
    counters["by_agent"][agent.get("key") or "(none)"] += 1
    tr.add("identity", "pass" if agent["key"] else "info",
           f"Agent {agent['key']} (from {agent['source']})" if agent["key"] else "No agent id - request treated as non-agent traffic",
           {**agent, "conversation_key": conv_key, "conversation_key_source": conv_src})

    # ---- agent access rules
    akey = agent.get("key") or ""
    for rule in sorted((cfg.get("agents") or {}).get("rules") or [], key=lambda r: -r.get("priority", 0)):
        if (akey and fn_any(akey, rule.get("agent_keys") or [])) or (agent.get("family") and agent["family"] in (rule.get("families") or [])):
            if rule.get("action") == "deny":
                tr.add("access", "block", f"Agent {akey} denied by rule '{rule.get('id')}'", {"rule": rule})
                raise GatewayError(403, "policy_access_denied", "request is denied by LLM Gateway policy", "policy_error", "access",
                                   extra={"rule": rule.get("id")})
            tr.add("access", "pass", f"Explicitly allowed by rule '{rule.get('id')}'")
            break
    else:
        tr.add("access", "pass", "No access rule matched - allowed")

    # ---- routing
    requested = body["model"]
    text = last_user_text(body["messages"])
    explicit = request.headers.get("x-provider-label") or body.get("provider_label")
    route, evals, observed = resolve_route(cfg, requested, text)
    if route:
        targets, pinned = route_targets(route, conv_key)
        route_id = route["id"]
        detail = f"Route '{route_id}' -> {targets[0]['model']} @ {targets[0]['provider_label']}" + (" (pinned)" if pinned else "")
        if observed:
            detail += f"; observe-only match: {', '.join(observed)}"
    else:
        provs = providers_for(cfg, requested)
        if explicit:
            provs = [p for p in provs if p["label"] == explicit]
            ctx["explicit_provider"] = True
        if not provs:
            tr.add("routing", "block", f"No route or provider serves '{requested}'", {"evaluations": evals})
            raise GatewayError(404, "model_not_found", f"The model '{requested}' does not exist or is not enabled on this app",
                               "invalid_request_error", "routing")
        provs = provs[:]
        random.shuffle(provs)
        targets, pinned, route_id = [{"provider_label": p["label"], "model": requested} for p in provs], False, "default"
        detail = f"Direct model request -> {requested} @ {targets[0]['provider_label']}" + (" (explicit provider, no failover)" if explicit else "")
    tr.add("routing", "warn" if observed and not route else "pass", detail,
           {"requested_model": requested, "route": route_id, "targets": targets, "pinned": pinned, "evaluations": evals,
            "observed_routes": observed, "decision": (route or {}).get("session", {}).get("route_decision", "per_conversation")})
    if observed:
        ctx["resp_headers"]["X-Quilr-Observed-Routes"] = ",".join(observed)

    # ---- per-agent model allowlist
    allow = ((cfg.get("agents") or {}).get("model_allowlist") or {}).get(akey) if akey else None
    if allow is not None:
        if not fn_any(requested, allow):
            tr.add("model_access", "block", f"'{requested}' is not in the model allowlist of {akey}", {"allowlist": allow})
            raise GatewayError(403, "policy_model_not_allowed", f"Model '{requested}' is not allowed for agent {akey}", "policy_error", "model_access")
        tr.add("model_access", "pass", f"'{requested}' is in the allowlist of {akey}", {"allowlist": allow})
    else:
        tr.add("model_access", "pass", "No agent model allowlist - app models allowed")

    # ---- admission limits & quotas
    check_admission_limits(cfg, ctx, tr)
    applied_quotas = quota_admission(cfg, ctx, tr)

    # ---- tool controls on the request history
    hist_calls = [c for m in body["messages"] if m.get("role") == "assistant" for c in (m.get("tool_calls") or [])]
    check_tool_calls(cfg, hist_calls, tr, "tools_request", "request history")

    # ---- guardian (request side), compaction, input token guards
    guardian_request(cfg, ctx, tr)
    await maybe_compact(cfg, ctx, tr)
    check_input_limits(cfg, ctx, tr)

    # ---- upstream with failover
    resp, served, attempts, fkind = await call_upstream(cfg, ctx, targets, ctx["upstream_messages"], tr)
    tr.add("upstream", "warn" if len(attempts) > 1 else "pass",
           f"Served by {served['model']} @ {served['provider_label']}" + (f" after {len(attempts)} attempts (failover: {fkind})" if len(attempts) > 1 else ""),
           {"attempts": attempts, "served": served, "failover": fkind})
    if route and (route.get("session") or {}).get("route_decision", "per_conversation") == "per_conversation":
        pins[(conv_key, route["id"])] = ({"provider_label": served["provider_label"], "model": served["model"]}, time.time())
    if route and (route.get("destination") or {}).get("type") == "weighted":
        unit = 1 if (route["destination"].get("mode") or "request_count") == "request_count" else (resp.get("usage") or {}).get("total_tokens", 1)
        weighted_counts[route["id"]][f"{served['provider_label']}:{served['model']}"] += unit

    choice = (resp.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    ctx["resp_content"] = ctext(msg.get("content")) if msg.get("content") else None

    # ---- tool controls on the response
    check_tool_calls(cfg, msg.get("tool_calls") or [], tr, "tools_response", "model response")

    # ---- guardian coding helpers (response side)
    async def call_again(messages):
        r2, _, _, _ = await call_upstream(cfg, ctx, [served], messages, tr, record=False)
        return ((r2.get("choices") or [{}])[0].get("message") or {})
    if ctx["resp_content"]:
        await guardian_response(cfg, ctx, tr, call_again)
    else:
        tr.add("deps", "skip", "No text content in the response")

    # ---- hallucination
    hallucination_check(cfg, ctx, tr)

    # ---- accounting
    usage = resp.get("usage") or {}
    pin_, pout = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    price = (cfg.get("model_prices") or {}).get(served["model"], {})
    spend = pin_ / 1000 * price.get("input_per_1k", 0) + pout / 1000 * price.get("output_per_1k", 0)
    w_add("app:in:minute", pin_)
    w_add("app:out:minute", pout)
    for a in applied_quotas:
        amt = {"input_tokens": pin_, "output_tokens": pout, "total_tokens": pin_ + pout, "spend_usd": spend}.get(a["metric"])
        if amt:
            w_add(a["key"], amt)
    counters["tokens_in"] += pin_
    counters["tokens_out"] += pout
    counters["spend_usd"] += spend
    counters["by_model"][served["model"]] += 1
    counters["by_route"][route_id] += 1
    tr.add("accounting", "pass", f"{pin_} in / {pout} out tokens, ${spend:.6f}", {"usage": usage, "spend_usd": round(spend, 6)})

    final_content = (ctx["resp_content"] or "") + (ctx.get("guardian_note") or "") if ctx["resp_content"] is not None else None
    if final_content is not None:
        msg = {**msg, "content": final_content}
    resp = {**resp, "model": served["model"], "choices": [{**choice, "message": msg}]}

    h = ctx["resp_headers"]
    h.update({"X-Quilr-Route": route_id, "X-Quilr-Served-Model": served["model"], "X-Quilr-Provider-Label": served["provider_label"],
              "X-Quilr-Cache": "BYPASS"})
    if agent.get("key"):
        h["X-Quilr-Agent"] = agent["key"]
    if len(attempts) > 1:
        h["X-Quilr-Attempts"] = str(len(attempts))
        h["X-Quilr-Failover"] = fkind or "route"
    tr.meta.update({"served_model": served["model"], "provider_label": served["provider_label"], "route": route_id})
    return resp, h


@app.post("/openai_compatible/v1/chat/completions")
@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    rid = "req_" + uuid.uuid4().hex[:20]
    tr = Trace(rid, "POST /openai_compatible/v1/chat/completions")
    ACTIVE["n"] += 1
    try:
        resp, headers = await chat_pipeline(request, tr)
        headers = {k: str(v) for k, v in headers.items()}
        headers["X-Quilr-Request-ID"] = rid
        tr.meta.update({"status": 200, "outcome": "allowed"})
        store_trace(tr)
        if tr.meta.get("stream"):
            return sse_stream(resp, headers)
        return JSONResponse(resp, headers=headers)
    except GatewayError as e:
        counters["blocked"] += 1
        counters["by_code"][e.code] += 1
        tr.meta.update({"status": e.status, "outcome": "blocked", "error_code": e.code, "blocked_stage": e.stage})
        store_trace(tr)
        return error_response(e, rid)
    except Exception as e:  # noqa
        tr.add("upstream", "block", f"Gateway internal error: {e}")
        tr.meta.update({"status": 500, "outcome": "error", "error_code": "internal_error"})
        store_trace(tr)
        return error_response(GatewayError(500, "internal_error", str(e), "server_error"), rid)
    finally:
        ACTIVE["n"] -= 1


# =========================================================== model listing
def grant_match(g, m) -> bool:
    checks = []
    if g.get("providers"):
        checks.append(m["provider_type"].lower() in [p.lower() for p in g["providers"]])
    if g.get("provider_labels"):
        checks.append(m["provider_label"].lower() in [p.lower() for p in g["provider_labels"]])
    if g.get("model_patterns"):
        checks.append(fn_any(m["id"], g["model_patterns"]))
    return bool(checks) and all(checks)


def visible_models(cfg, agent, include_hidden: bool, tr: Trace):
    models = all_models(cfg)
    decisions = []
    allow = ((cfg.get("agents") or {}).get("model_allowlist") or {}).get(agent.get("key") or "")
    if allow is not None:
        for m in models:
            if not fn_any(m["id"], allow):
                decisions.append({"id": m["id"], "visible": False, "reason": f"not in allowlist of {agent['key']}"})
        models = [m for m in models if fn_any(m["id"], allow)]
    mv = cfg.get("model_visibility") or {}
    if mv.get("listing", "on") == "off":
        tr.add("visibility", "warn", "Model listing is Off - empty list returned", {"decisions": decisions})
        return []
    hidden = {}
    show = mv.get("show_only") or []
    for m in models:
        if show and not any(grant_match(g, m) for g in show):
            hidden[m["id"]] = "not matched by any show-only grant"
        if any(grant_match(g, m) for g in mv.get("hide") or []):
            hidden[m["id"]] = "matched a hide grant"
    if mv.get("undated_aliases"):
        ids = [m["id"] for m in models if m["id"] not in hidden]
        for i in ids:
            if any(re.fullmatch(re.escape(i) + r"-(\d{4}-\d{2}-\d{2}|\d{8})", j) for j in ids):
                hidden[i] = "undated alias of a dated model"
    hm = mv.get("hidden_models", "never")
    reveal = hm == "always" or (hm == "on_request" and include_hidden)
    out = []
    for m in models:
        item = {"id": m["id"], "object": "model", "created": 0, "owned_by": m["provider_type"]}
        if m["id"] in hidden:
            decisions.append({"id": m["id"], "visible": reveal, "reason": hidden[m["id"]] + ("; returned as hidden" if reveal else "")})
            if reveal:
                out.append({**item, "quilr_visibility": "hidden"})
        else:
            decisions.append({"id": m["id"], "visible": True, "reason": "listed"})
            out.append(item)
    note = f"{len(out)} listed, {len(hidden)} hidden" + (" (hidden models revealed)" if reveal else "")
    if include_hidden and not reveal:
        note += "; include_hidden ignored (Hidden models = Never)"
    tr.add("visibility", "pass", note, {"decisions": decisions, "hidden_models": hm, "include_hidden_requested": include_hidden})
    return out


@app.get("/openai_compatible/v1/models")
@app.get("/v1/models")
async def list_models(request: Request):
    rid = "req_" + uuid.uuid4().hex[:20]
    tr = Trace(rid, "GET /openai_compatible/v1/models")
    try:
        check_auth(request, tr)
        agent = identify_agent(request, {})
        tr.add("identity", "pass" if agent["key"] else "info", f"Agent {agent['key']}" if agent["key"] else "No agent id", agent)
        inc = request.query_params.get("include_hidden", "").lower() == "true" or request.headers.get("x-quilr-include-hidden", "").lower() == "true"
        data = visible_models(CONFIG, agent, inc, tr)
        tr.meta.update({"status": 200, "outcome": "listed", "agent": agent.get("key")})
        store_trace(tr)
        return JSONResponse({"object": "list", "data": data}, headers={"X-Quilr-Request-ID": rid})
    except GatewayError as e:
        tr.meta.update({"status": e.status, "outcome": "blocked", "error_code": e.code})
        store_trace(tr)
        return error_response(e, rid)


@app.get("/openai_compatible/v1/models/{model_id}")
@app.get("/v1/models/{model_id}")
async def get_model(model_id: str, request: Request):
    rid = "req_" + uuid.uuid4().hex[:20]
    tr = Trace(rid, f"GET /openai_compatible/v1/models/{model_id}")
    try:
        check_auth(request, tr)
        m = next((m for m in all_models(CONFIG) if m["id"] == model_id), None)
        if not m:
            raise GatewayError(404, "model_not_found", f"The model '{model_id}' does not exist", "invalid_request_error")
        return JSONResponse({"id": m["id"], "object": "model", "created": 0, "owned_by": m["provider_type"]}, headers={"X-Quilr-Request-ID": rid})
    except GatewayError as e:
        return error_response(e, rid)


# =============================================================== validation
TRAITS = {"destructive", "open_world", "not_read_only", "read_only", "idempotent"}
OPS = {"is", "is_not", "one_of", "contains", "starts_with", "ends_with", "matches", "exists", "is_empty"}
SEVERITIES = {None, "very_low", "low", "medium", "high", "critical", "very_critical"}
METRICS = {"requests", "input_tokens", "output_tokens", "total_tokens", "spend_usd"}
GROUP_BY = {"agent.key", "agent.family", "agent.run_id", "user.email", "application.key"}
FAILOVER_ON = {"timeout", "connection", "rate_limit", "server_error", "auth", "not_found", "prompt_too_long", "content_filter"}


def validate(cfg: dict, section: str = None) -> dict:
    errors, warnings = [], []
    E = lambda p, m: errors.append({"path": p, "message": m})
    W = lambda p, m: warnings.append({"path": p, "message": m})
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    labels = {p.get("label"): p for p in cfg.get("providers") or []}
    models = {m for p in cfg.get("providers") or [] for m in p.get("models", [])}

    def check_quotas(qs, base):
        ids = set()
        for i, q in enumerate(qs or []):
            p = f"{base}[{i}]"
            if not q.get("id"):
                E(p + ".id", "Budget ID is required (keep it stable so usage carries over)")
            elif q["id"] in ids:
                E(p + ".id", f"Duplicate budget id '{q['id']}'")
            ids.add(q.get("id"))
            if q.get("metric") not in METRICS:
                E(p + ".metric", f"metric must be one of {sorted(METRICS)}")
            if not num(q.get("limit")) or q.get("limit", 0) <= 0:
                E(p + ".limit", "limit must be a number above zero")
            w = q.get("window") or {}
            if w.get("kind") not in ("rolling", "calendar", "lifetime"):
                E(p + ".window.kind", "window.kind must be rolling, calendar or lifetime")
            if w.get("kind") != "lifetime" and w.get("unit") not in UNIT_SECS:
                E(p + ".window.unit", f"window.unit must be one of {list(UNIT_SECS)}")
            for g in q.get("group_by") or []:
                if g not in GROUP_BY:
                    E(p + ".group_by", f"'{g}' is not a supported group_by field")
            if q.get("missing_id", "allow") not in ("allow", "refuse"):
                E(p + ".missing_id", "missing_id must be allow or refuse")
            if q.get("metric") == "spend_usd":
                for m in models:
                    if m not in (cfg.get("model_prices") or {}):
                        W(p, f"Spend budget: model '{m}' has no price and will count as $0")

    if section in (None, "routing"):
        r = cfg.get("routing") or {}
        thr = r.get("topic_threshold", 0.5)
        if not num(thr) or not 0 <= thr <= 1:
            E("routing.topic_threshold", "topic_threshold must be between 0 and 1")
        ids = set()
        for i, rt in enumerate(r.get("routes") or []):
            p = f"routing.routes[{i}]"
            if not rt.get("id"):
                E(p + ".id", "route id is required")
            elif rt["id"] in ids:
                E(p + ".id", f"duplicate route id '{rt['id']}'")
            ids.add(rt.get("id"))
            if rt.get("mode", "active") not in ("active", "observe", "disabled"):
                E(p + ".mode", "mode must be active, observe or disabled")
            if not (isinstance(rt.get("rank"), int) and 1 <= rt["rank"] <= 9999):
                E(p + ".rank", "rank must be an integer 1-9999")
            topics = (rt.get("conditions") or {}).get("topics")
            if topics is not None:
                if not (1 <= len(topics) <= 8):
                    E(p + ".conditions.topics", "topics must have 1 to 8 items")
                for t in topics:
                    if not (1 <= len(t) <= 300):
                        E(p + ".conditions.topics", "each topic must be 1 to 300 characters")
            d = rt.get("destination") or {}
            if d.get("type") == "weighted":
                mem = d.get("members") or []
                if not mem:
                    E(p + ".destination.members", "weighted destination needs members")
                if any(not (isinstance(m.get("weight"), int) and 1 <= m["weight"] <= 100) for m in mem):
                    E(p + ".destination.members", "each weight must be an integer 1-100")
                if sum(m.get("weight", 0) for m in mem) != 100:
                    E(p + ".destination.members", "weights must total 100")
                if d.get("mode", "request_count") not in ("request_count", "token"):
                    E(p + ".destination.mode", "mode must be request_count or token")
                tl = mem
            elif d.get("type") == "ordered":
                tl = d.get("targets") or []
                if not tl:
                    E(p + ".destination.targets", "ordered destination needs targets")
            else:
                E(p + ".destination.type", "destination.type must be ordered or weighted")
                tl = []
            for t in tl:
                prov = labels.get(t.get("provider_label"))
                if not prov:
                    E(p + ".destination", f"unknown provider_label '{t.get('provider_label')}'")
                elif t.get("model") not in prov.get("models", []):
                    E(p + ".destination", f"provider '{t['provider_label']}' does not serve '{t.get('model')}'")
            for m in (rt.get("match") or {}).get("requested_models") or []:
                if m in models:
                    W(p + ".match", f"alias '{m}' shadows a real model name")
        fo = r.get("failover") or {}
        if not (1 <= fo.get("max_attempts", 3) <= 3):
            E("routing.failover.max_attempts", "max_attempts must be 1-3 (includes the first send)")
        if not (0 <= fo.get("same_target_retries", 0) <= 2):
            E("routing.failover.same_target_retries", "same_target_retries must be 0-2")
        if not (1000 <= fo.get("total_timeout_ms", 60000) <= 600000):
            E("routing.failover.total_timeout_ms", "total time budget must be 1-600 s")
        at = fo.get("attempt_timeout_ms", 0)
        if at and not (1000 <= at <= 300000):
            E("routing.failover.attempt_timeout_ms", "per-try timeout must be off (0) or 1-300 s")
        for o in fo.get("on") or []:
            if o not in FAILOVER_ON:
                E("routing.failover.on", f"'{o}' is not a failover trigger")
        if len(fo.get("fallbacks") or []) > 8:
            E("routing.failover.fallbacks", "at most 8 backup models")
    if section in (None, "tool_controls"):
        tc = cfg.get("tool_controls") or {}
        ids = set()
        for i, rule in enumerate(tc.get("rules") or []):
            p = f"tool_controls.rules[{i}]"
            if rule.get("id") in ids:
                E(p + ".id", f"duplicate rule id '{rule.get('id')}'")
            ids.add(rule.get("id"))
            if rule.get("decision", "deny") not in ("allow", "deny"):
                E(p + ".decision", "decision must be allow or deny")
            for t in rule.get("traits") or []:
                if t not in TRAITS:
                    E(p + ".traits", f"'{t}' is not a trait ({sorted(TRAITS)})")
            for c in rule.get("arguments") or []:
                if c.get("op") not in OPS:
                    E(p + ".arguments", f"operator '{c.get('op')}' not supported ({sorted(OPS)})")
                if not c.get("path"):
                    E(p + ".arguments", "argument path is required (e.g. .visibility)")
            if rule.get("severity") not in SEVERITIES:
                E(p + ".severity", "severity must be very_low/low/medium/high/critical/very_critical")
            if not rule.get("tools") and not rule.get("traits") and not rule.get("arguments"):
                W(p, "rule matches every tool call")
        for name, tr_ in (tc.get("tool_traits") or {}).items():
            for t in tr_:
                if t not in TRAITS:
                    E(f"tool_controls.tool_traits.{name}", f"unknown trait '{t}'")
        if tc.get("default_decision", "allow") not in ("allow", "deny"):
            E("tool_controls.default_decision", "must be allow or deny")
    if section in (None, "limits"):
        lim = cfg.get("limits") or {}
        for k, v in lim.items():
            if k == "quotas":
                continue
            if v is not None and (not num(v) or v <= 0):
                E(f"limits.{k}", "must be a positive number or null (unlimited)")
        if lim.get("max_tokens_per_request") and lim.get("output_tokens_per_minute") and lim["max_tokens_per_request"] > lim["output_tokens_per_minute"]:
            W("limits.max_tokens_per_request", "larger than the output tokens per minute limit")
        check_quotas(lim.get("quotas"), "limits.quotas")
    if section in (None, "agents"):
        a = cfg.get("agents") or {}
        for i, rule in enumerate(a.get("rules") or []):
            if rule.get("action") not in ("allow", "deny"):
                E(f"agents.rules[{i}].action", "action must be allow or deny")
            if not rule.get("agent_keys") and not rule.get("families"):
                E(f"agents.rules[{i}]", "rule needs agent_keys or families")
            for k in rule.get("agent_keys") or []:
                if "/" not in k:
                    W(f"agents.rules[{i}].agent_keys", f"'{k}' has no family prefix (e.g. custom/{k})")
        for k, lst in (a.get("model_allowlist") or {}).items():
            for m in lst:
                if m not in models and not any(m in ((rt.get("match") or {}).get("requested_models") or []) for rt in (cfg.get("routing") or {}).get("routes") or []):
                    W(f"agents.model_allowlist.{k}", f"'{m}' is neither a served model nor a route alias")
        check_quotas(a.get("quotas"), "agents.quotas")
    if section in (None, "compaction"):
        c = cfg.get("compaction") or {}
        mu, mt, keep = c.get("max_user_messages"), c.get("max_tokens"), c.get("keep_latest_user_turns", 5)
        if c.get("enabled") and not mu and not mt:
            E("compaction", "set at least one of max_user_messages or max_tokens")
        if mu is not None and not (2 <= mu <= 10000):
            E("compaction.max_user_messages", "must be 2-10,000")
        if mt is not None and not (1000 <= mt <= 2000000):
            E("compaction.max_tokens", "must be 1,000-2,000,000")
        if not (1 <= keep <= 100):
            E("compaction.keep_latest_user_turns", "must be 1-100")
        if mu and keep >= mu:
            E("compaction.keep_latest_user_turns", "must be fewer than max_user_messages")
        if c.get("enabled") and c.get("summary_model") not in models:
            E("compaction.summary_model", f"summary model '{c.get('summary_model')}' is not served by any provider")
        if not (256 <= c.get("max_summary_tokens", 2000) <= 16000):
            E("compaction.max_summary_tokens", "must be 256-16,000")
        if len(c.get("instructions") or "") > 8192:
            E("compaction.instructions", "at most 8,192 characters")
    if section in (None, "hallucination"):
        h = cfg.get("hallucination") or {}
        t = h.get("threshold", 0.8)
        if not num(t) or not 0 <= t <= 1:
            E("hallucination.threshold", "threshold must be between 0 and 1")
        elif abs(round(t / 0.05) * 0.05 - t) > 1e-9:
            W("hallucination.threshold", "the console uses steps of 0.05")
        if h.get("action", "monitor") not in ("monitor", "block"):
            E("hallucination.action", "action must be monitor or block")
        if h.get("risk_level", "medium") not in ("low", "medium", "high"):
            E("hallucination.risk_level", "risk_level must be low, medium or high")
        if h.get("severity") not in SEVERITIES:
            E("hallucination.severity", "invalid severity")
        if h.get("action") == "block":
            W("hallucination", "block only applies to non-streaming responses; streaming is never checked")
    if section in (None, "guardian_agent"):
        g = cfg.get("guardian_agent")
        if g is not None:
            if not isinstance(g.get("enabled"), bool):
                E("guardian_agent.enabled", "enabled must be true or false")
            ta = g.get("task_adherence") or {}
            ch = g.get("coding_helpers") or {}
            if ta.get("sensitivity", "medium") not in ("low", "medium", "high"):
                E("guardian_agent.task_adherence.sensitivity", "sensitivity must be low, medium or high")
            if ta.get("action", "nudge") not in ("nudge", "block"):
                E("guardian_agent.task_adherence.action", "action must be nudge or block")
            if ta.get("enabled") and not (g.get("agent_purpose") or "").strip():
                E("guardian_agent.agent_purpose", "task adherence needs an agent purpose")
            if len(re.findall(r"[.!?](\s|$)", g.get("agent_purpose") or "")) > 1:
                W("guardian_agent.agent_purpose", "the purpose should be one sentence")
            if ta.get("enabled") and len(kw(g.get("agent_purpose", ""))) < 4:
                W("guardian_agent.agent_purpose", "purpose is very short - adherence scoring will be noisy")
            for k in ("enabled", "dependency_security_check", "latest_version_suggestions"):
                if k in ch and not isinstance(ch[k], bool):
                    E(f"guardian_agent.coding_helpers.{k}", "must be true or false")
            if ch.get("enabled") and not (ch.get("dependency_security_check") or ch.get("latest_version_suggestions")):
                W("guardian_agent.coding_helpers", "coding helpers on but both checks off")
            if g.get("enabled"):
                W("guardian_agent", "plan for ~350 ms median extra latency per request (experimental feature)")
    if section in (None, "model_visibility"):
        mv = cfg.get("model_visibility") or {}
        if mv.get("model_lists", "both") not in ("both", "api", "console"):
            E("model_visibility.model_lists", "must be both, api or console")
        if mv.get("listing", "on") not in ("on", "off"):
            E("model_visibility.listing", "must be on or off")
        if mv.get("hidden_models", "never") not in ("never", "on_request", "always"):
            E("model_visibility.hidden_models", "must be never, on_request or always")
        for key in ("show_only", "hide"):
            gs = mv.get(key) or []
            if len(gs) > 16:
                E(f"model_visibility.{key}", "at most 16 grants per rule")
            for i, gr in enumerate(gs):
                for f in ("providers", "provider_labels", "model_patterns"):
                    vals = gr.get(f) or []
                    if len(vals) > 128:
                        E(f"model_visibility.{key}[{i}].{f}", "at most 128 values")
                    if any(len(v) > 256 for v in vals):
                        E(f"model_visibility.{key}[{i}].{f}", "values at most 256 characters")
                if not any(gr.get(f) for f in ("providers", "provider_labels", "model_patterns")):
                    E(f"model_visibility.{key}[{i}]", "a grant needs at least one field")
                for lb in gr.get("provider_labels") or []:
                    if lb not in labels:
                        W(f"model_visibility.{key}[{i}].provider_labels", f"unknown provider label '{lb}'")
        if mv.get("show_only"):
            ms = all_models(cfg)
            if not any(grant_match(g, m) for g in mv["show_only"] for m in ms):
                W("model_visibility.show_only", "no model matches any show-only grant - the list will be empty")
        W("model_visibility", "visibility filters lists only - it never blocks a call (use allowlists for that)")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


# ==================================================================== admin
def admin(request: Request):
    if request.headers.get("x-admin-token") != ADMIN_TOKEN:
        raise GatewayError(401, "unauthorized", "Admin token required", "authentication_error")


@app.get("/health")
async def health():
    return {"ok": True, "service": "gateway-sim", "providers": [p["label"] for p in CONFIG["providers"]], "traces": len(traces)}


@app.get("/admin/config")
async def get_config(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    return CONFIG


@app.get("/admin/config/default")
async def get_default(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    return load_default()


@app.put("/admin/config")
async def put_config(request: Request):
    global CONFIG
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    new = await request.json()
    res = validate(new)
    if not res["ok"] and request.query_params.get("force") != "true":
        return JSONResponse({"ok": False, "validation": res}, status_code=422)
    CONFIG = new
    save_config()
    return {"ok": True, "validation": res}


@app.put("/admin/config/{section}")
async def put_section(section: str, request: Request):
    global CONFIG
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    value = await request.json()
    new = copy.deepcopy(CONFIG)
    new[section] = value
    res = validate(new, section)
    if not res["ok"] and request.query_params.get("force") != "true":
        return JSONResponse({"ok": False, "validation": res}, status_code=422)
    CONFIG = new
    save_config()
    return {"ok": True, "validation": res}


@app.post("/admin/config/reset")
async def reset_config(request: Request):
    global CONFIG
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    body = {}
    try:
        body = await request.json()
    except Exception:
        pass
    d = load_default()
    if body.get("section"):
        CONFIG = {**CONFIG, body["section"]: d.get(body["section"])}
    else:
        CONFIG = d
    save_config()
    return {"ok": True}


@app.post("/admin/validate")
async def validate_endpoint(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    body = await request.json()
    cfg = copy.deepcopy(CONFIG)
    if body.get("section") and "value" in body:
        cfg[body["section"]] = body["value"]
    elif body.get("config"):
        cfg = body["config"]
    return validate(cfg, body.get("section"))


@app.post("/admin/reset-counters")
async def reset_counters(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    reset_state()
    return {"ok": True}


@app.get("/admin/traces")
async def list_traces(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    limit = int(request.query_params.get("limit", 40))
    out = []
    for t in list(traces)[-limit:][::-1]:
        out.append({"request_id": t["request_id"], "endpoint": t["endpoint"], "ts": t["ts"], "duration_ms": t["duration_ms"],
                    **{k: t["meta"].get(k) for k in ("status", "outcome", "error_code", "blocked_stage", "requested_model",
                                                      "served_model", "route", "agent")}})
    return out


@app.get("/admin/traces/{rid}")
async def get_trace(rid: str, request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    t = traces_by_id.get(rid)
    return t if t else JSONResponse({"error": "not found"}, status_code=404)


@app.get("/admin/stats")
async def get_stats(request: Request):
    try:
        admin(request)
    except GatewayError as e:
        return error_response(e, "admin")
    return {**counters, "spend_usd": round(counters["spend_usd"], 6), "active": ACTIVE["n"],
            "weighted": {k: dict(v) for k, v in weighted_counts.items()}, "pins": len(pins), "summaries": len(summaries)}
