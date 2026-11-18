"""AI orchestration: Claude first (configurable), OpenAI as a fallback, and a rule-based
fallback when no key is configured, so the platform still works in a demo without keys.

Every AI output is stored as *inference*. Facts come only from fetched sources.
"""
import json
import os
import re

from . import db

DEFAULT_CLAUDE_MODEL = os.environ.get("AIGTM_CLAUDE_MODEL", "claude-opus-5-5")
DEFAULT_OPENAI_MODEL = os.environ.get("AIGTM_OPENAI_MODEL", "gpt-4.1-mini")

_clients = {}


class AIUnavailable(Exception):
    pass


class AILimitReached(Exception):
    pass


def providers_available():
    return {"claude": bool(os.environ.get("ANTHROPIC_API_KEY")), "openai": bool(os.environ.get("OPENAI_API_KEY"))}


def _claude():
    if "claude" not in _clients:
        import anthropic

        _clients["claude"] = anthropic.Anthropic(max_retries=2, timeout=120)
    return _clients["claude"]


def _openai():
    if "openai" not in _clients:
        import openai

        _clients["openai"] = openai.OpenAI(max_retries=2, timeout=120)
    return _clients["openai"]


def _extract_json(text):
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    for opener, closer in (("{", "}"), ("[", "]")):
        s, e = text.find(opener), text.rfind(closer)
        if s != -1 and e > s:
            try:
                return json.loads(text[s:e + 1])
            except json.JSONDecodeError:
                continue
    raise ValueError("Model did not return JSON")


def _call_claude(model, system, prompt, effort, max_tokens):
    import anthropic

    client = _claude()
    kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": prompt}])
    try:
        # Opus 5.5: thinking is always on; effort controls depth. Server-side fallback on refusals.
        resp = client.beta.messages.create(
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": effort}, **kwargs)
    except TypeError:
        # Older SDK on Python 3.9 (local dev): send the newer fields as raw body fields.
        resp = client.messages.create(
            extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
            extra_body={"output_config": {"effort": effort}, "fallbacks": "default"}, **kwargs)
    except anthropic.BadRequestError:
        # A model that does not take the fallback beta or effort: plain request.
        resp = client.messages.create(**kwargs)
    if resp.stop_reason == "refusal":
        raise AIUnavailable("Claude declined this request")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    return text


def _call_openai(model, system, prompt, max_tokens):
    client = _openai()
    resp = client.chat.completions.create(
        model=model, max_tokens=max_tokens, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
    )
    return resp.choices[0].message.content


def complete_json(tenant, system, prompt, effort="low", max_tokens=8000):
    """Run one structured task. Returns (parsed_json, provider_name). Raises AIUnavailable."""
    gov = (tenant.get("config") or {}).get("governance", {})
    limit = int(gov.get("monthly_ai_limit") or 0)
    if limit and db.get_usage(tenant["id"]).get("ai_calls", 0) >= limit:
        raise AILimitReached("Monthly AI call limit (%d) reached for this workspace" % limit)
    pref = gov.get("ai_provider", "auto")
    order = {"claude": ["claude", "openai"], "openai": ["openai", "claude"]}.get(pref, ["claude", "openai"])
    avail = providers_available()
    system = system + "\n\nReturn only valid JSON. No prose outside the JSON."
    errors = []
    for p in order:
        if not avail[p]:
            continue
        try:
            if p == "claude":
                text = _call_claude(gov.get("claude_model") or DEFAULT_CLAUDE_MODEL, system, prompt, effort, max_tokens)
            else:
                text = _call_openai(gov.get("openai_model") or DEFAULT_OPENAI_MODEL, system, prompt, min(max_tokens, 8000))
            db.bump_usage(tenant["id"], "ai_calls")
            return _extract_json(text), p
        except Exception as e:  # try the next provider, keep the error for the job log
            errors.append("%s: %s" % (p, str(e)[:200]))
    raise AIUnavailable("; ".join(errors) or "No AI provider key configured")


def has_ai():
    a = providers_available()
    return a["claude"] or a["openai"]


def client_context(cfg):
    """Compact description of the client used in every prompt."""
    c, icp = cfg.get("company", {}), cfg.get("icp", {})
    prods = "; ".join("%s: %s" % (p.get("name"), p.get("description", "")) for p in c.get("products", []))
    return (
        "CLIENT (the seller): %s (%s)\nValue proposition: %s\nProducts/services: %s\n"
        "ICP: industries=%s; regions=%s; size=%s; %s\nExclusions: %s\nObjectives: %s\nResearch instructions: %s"
        % (c.get("name"), c.get("website"), c.get("value_prop"), prods,
           ", ".join(icp.get("industries", [])), ", ".join(icp.get("regions", [])), icp.get("company_size", ""),
           icp.get("description", ""), ", ".join(icp.get("exclusions", [])),
           "; ".join(cfg.get("objectives", {}).get("business", [])), cfg.get("research_instructions", ""))
    )
