"""
Local linter for Quilr AI LLM Gateway policy settings used by the lab.
Ranges and allowed values follow https://docs.quilrai.dev/llm-gateway.
"""
import fnmatch
import re

UNIT_SECS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000, "year": 31536000}
STOP = set("""a an the and or of to in on for with is are was were be been being it this that these those i you we they he she
my our your me us at by from as about into can could would should will just please do does did have has had not no yes what which
who how why when where there here so if then than too very also any some all more most such only own same other its""".split())


def stem(w):
    for suf in ("ing", "ed", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)]
            break
    return w[:5]


def kw(text):
    return {stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in STOP}


def fn_any(value, patterns):
    v = (value or "").lower()
    return any(fnmatch.fnmatch(v, str(p).lower()) for p in patterns or [])


def all_models(cfg):
    out, seen = [], set()
    for p in cfg.get("providers") or []:
        for m in p.get("models", []):
            if m not in seen:
                seen.add(m)
                out.append({"id": m, "provider_type": p["type"], "provider_label": p["label"]})
    return out


def grant_match(g, m) -> bool:
    checks = []
    if g.get("providers"):
        checks.append(m["provider_type"].lower() in [p.lower() for p in g["providers"]])
    if g.get("provider_labels"):
        checks.append(m["provider_label"].lower() in [p.lower() for p in g["provider_labels"]])
    if g.get("model_patterns"):
        checks.append(fn_any(m["id"], g["model_patterns"]))
    return bool(checks) and all(checks)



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


