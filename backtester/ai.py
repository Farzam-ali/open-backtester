"""AI assistant for the Strategy builder: turns a description in plain words into builder rules, with YOUR OWN key.

Providers: Anthropic (Claude), OpenAI, or any OpenAI-compatible service (OpenRouter, Groq, Google Gemini's OpenAI
endpoint, a local Ollama / LM Studio ...). The request goes straight from this computer to the provider you choose.
The key is kept in ai_settings.json in the open-backtester folder (listed in .gitignore - never commit it) or read from
the ANTHROPIC_API_KEY / OPENAI_API_KEY environment variables. The page never gets the key back, only its last 4 characters.

The AI only fills in the builder's fixed blocks (a JSON spec). It never writes code: the answer is checked by the same
strict validator as the page, and the Python file is generated from the checked spec.
"""
import ipaddress
import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

from . import builder as B
from . import engine as E

SETTINGS = os.environ.get("OB_AI_SETTINGS") or os.path.join(E.ROOT, "ai_settings.json")
PROVIDERS = {
    "anthropic": {"label": "Anthropic (Claude)", "base_url": "https://api.anthropic.com", "model": "claude-sonnet-5-5",
                  "env": "ANTHROPIC_API_KEY", "key_help": "Create a key in the Claude Console: https://platform.claude.com"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "", "env": "OPENAI_API_KEY",
               "key_help": "Create a key at https://platform.openai.com/api-keys and type the model name you want to use."},
    "custom": {"label": "Other (OpenAI-compatible: OpenRouter, Groq, Gemini, Ollama, LM Studio ...)", "base_url": "", "model": "",
               "env": "", "key_help": "Enter the service's OpenAI-compatible base URL (ending in /v1) and model name. "
                                      "Local servers such as Ollama (http://localhost:11434/v1) need no key."},
}
MAX_PROMPT = 4000

SYSTEM = """You turn trading strategy ideas into rules for a no-code strategy builder. The builder only has the blocks
described below; you can't add others. Reply with ONE JSON object and nothing else:
{"spec": <the strategy, exactly in the format below>, "notes": "<1-4 short sentences for a beginner>"}
In "notes": say what you assumed (time frame, stop, target, times...) and anything in the idea the blocks can't do and
how you approximated it. Keep the user's numbers. If the idea leaves something out, pick common, sensible defaults
(e.g. stop 1.5 x ATR, target 2R) and say so. Give it a short name. Don't promise profits or give financial advice.

""" + B.SPEC_DOC


class AIError(Exception):
    pass


def _ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _read():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _key(d):
    prov = PROVIDERS.get(d.get("provider") or "anthropic", PROVIDERS["anthropic"])
    if d.get("api_key"):
        return d["api_key"], "saved"
    if prov["env"] and os.environ.get(prov["env"]):
        return os.environ[prov["env"]], "environment variable " + prov["env"]
    return "", ""


def public_settings():
    """What the page may see: never the key itself."""
    d = _read()
    prov = d.get("provider") or "anthropic"
    key, where = _key(d)
    return {"provider": prov, "model": d.get("model") or PROVIDERS.get(prov, {}).get("model", ""),
            "base_url": d.get("base_url") or "", "has_key": bool(key), "key_hint": ("…" + key[-4:]) if len(key) >= 8 else "",
            "key_source": where, "providers": {k: {x: v[x] for x in ("label", "base_url", "model", "key_help")} for k, v in PROVIDERS.items()},
            "settings_file": os.path.relpath(SETTINGS, E.ROOT) if SETTINGS.startswith(E.ROOT) else SETTINGS}


def _check_url(url):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("the base URL must start with https:// (or http:// for a server on this computer)")
    if u.scheme == "http":
        host = u.hostname
        local = host == "localhost"
        try:
            local = local or ipaddress.ip_address(host).is_loopback
        except ValueError:
            pass
        if not local:
            raise ValueError("plain http:// is only allowed for a server on this computer (localhost); use https://")
    return url.rstrip("/")


def save_settings(body):
    d = _read()
    prov = body.get("provider", d.get("provider") or "anthropic")
    if prov not in PROVIDERS:
        raise ValueError("unknown provider")
    if prov != d.get("provider"):
        d.pop("base_url", None)
    d["provider"] = prov
    model = str(body.get("model", d.get("model", "")) or "").strip()
    if len(model) > 120 or any(ch in model for ch in "\r\n\t"):
        raise ValueError("that model name doesn't look right")
    d["model"] = model
    url = str(body.get("base_url", d.get("base_url", "")) or "").strip()
    d["base_url"] = _check_url(url) if url else ""
    if prov == "custom" and not d["base_url"]:
        raise ValueError("enter the base URL of the service (ending in /v1)")
    if body.get("clear_key"):
        d.pop("api_key", None)
    key = str(body.get("api_key") or "").strip()
    if key:
        if len(key) > 500 or any(ch in key for ch in "\r\n\t "):
            raise ValueError("that key doesn't look right (no spaces or line breaks)")
        d["api_key"] = key
    tmp = SETTINGS + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)          # readable only by you (macOS / Linux)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, SETTINGS)
    return public_settings()


def _post(url, headers, payload, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "open-backtester", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx() if url.startswith("https") else None) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read() or b"{}")
            msg = (err.get("error") or {}).get("message") if isinstance(err.get("error"), dict) else err.get("error") or err.get("message")
        except ValueError:
            msg = ""
        hint = {401: "the API key was not accepted", 403: "this key isn't allowed to use that model",
                404: "the model name or base URL wasn't found", 429: "too many requests or no credit left on the account",
                529: "the service is busy - try again in a minute"}.get(e.code, "")
        raise AIError(f"The AI service answered {e.code}" + (f" ({hint})" if hint else "") + (f": {str(msg)[:300]}" if msg else ""))
    except urllib.error.URLError as e:
        r = str(getattr(e, "reason", e))
        if "CERTIFICATE_VERIFY_FAILED" in r:
            r += (" - on macOS run 'Install Certificates.command' in your Python folder (Applications > Python 3.x), "
                  "then try again")
        raise AIError("Couldn't reach the AI service: " + r)
    except (TimeoutError, OSError) as e:
        raise AIError(f"Couldn't reach the AI service: {e}")
    except ValueError:
        raise AIError("The AI service sent an answer that isn't JSON")


def _chat(d, key, messages):
    prov = d.get("provider") or "anthropic"
    P = PROVIDERS[prov]
    model = d.get("model") or P["model"]
    if not model:
        raise AIError("Type the model name in the AI settings (your provider lists them).")
    base = d.get("base_url") or P["base_url"]
    if prov == "anthropic":
        if not key:
            raise AIError("Add your Anthropic API key in the AI settings first.")
        out = _post(base + "/v1/messages", {"x-api-key": key, "anthropic-version": "2026-10-21"},
                    {"model": model, "max_tokens": 8000, "system": SYSTEM, "messages": messages})
        text = "".join(b.get("text", "") for b in out.get("content", []) if b.get("type") == "text")
        if out.get("stop_reason") == "max_tokens" and not text.strip().endswith("}"):
            raise AIError("The answer was cut off - try a shorter description.")
        return text
    if not key and prov == "openai":
        raise AIError("Add your OpenAI API key in the AI settings first.")
    out = _post(base + "/chat/completions", {"Authorization": "Bearer " + key} if key else {},
                {"model": model, "messages": [{"role": "system", "content": SYSTEM}] + messages})
    try:
        return out["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise AIError("The AI service sent an answer in an unexpected format")


def _parse(text):
    """The first JSON object in the text (models sometimes wrap it in ``` fences or add a sentence)."""
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = json.JSONDecoder().raw_decode(text[i:])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        i = text.find("{", i + 1)
    raise ValueError("the answer had no JSON object")


def ask(prompt, current=None):
    """Plain-words idea -> {"spec": checked spec, "notes": str, "english": [...]}. One automatic retry if the AI's rules
    don't pass the builder's checks."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("describe the strategy first")
    if len(prompt) > MAX_PROMPT:
        raise ValueError(f"please keep the description under {MAX_PROMPT} characters")
    d = _read()
    key, _ = _key(d)
    user = "Strategy idea:\n" + prompt
    if current:
        try:
            cur = B.spec_for_file(B.validate(current))
            user += ("\n\nThe builder currently holds this strategy. If the idea asks to change or add to it, start from it; "
                     "if it describes a new strategy, ignore it:\n" + json.dumps(cur))
        except B.SpecError:
            pass
    messages = [{"role": "user", "content": user}]
    problem = ""
    for attempt in range(2):
        text = _chat(d, key, messages)
        try:
            obj = _parse(text)
            spec = obj.get("spec", obj) if isinstance(obj.get("spec", obj), dict) else obj
            clean = B.validate(spec)
            notes = str(obj.get("notes") or "")[:1500] if "spec" in obj else ""
            return {"spec": B.spec_for_file(clean), "notes": notes, "english": B.english(clean)}
        except B.SpecError as e:
            problem = "; ".join(e.errors)
        except ValueError as e:
            problem = str(e)
        messages += [{"role": "assistant", "content": text[:20000] or "(empty)"},
                     {"role": "user", "content": "The builder can't use that: " + problem +
                      ". Reply again with the corrected JSON object only, using only the blocks described."}]
    raise AIError("The AI's answer didn't fit the builder (" + problem[:400] + "). Try describing the rules more simply, "
                  "or build it with the blocks below.")
