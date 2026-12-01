import json
import urllib.error
import urllib.request
from flask import current_app

DEFAULT_PROVIDER_MODELS = {
    "gemini": "gemini-3.8-flash",
    "groq": "llama-3.3-70b-versatile",
    "openrouter": "openrouter/free",
    "openai": "gpt-4o-mini",
}

DEFAULT_FALLBACK_MODELS = {
    "gemini": ("gemini-3.5-flash-lite",),
    "groq": ("llama-3.1-8b-instant",),
    "openrouter": ("openrouter/free",),
    "openai": (),
}

OPENAI_COMPAT_CHAT_URLS = {
    "openai": "https://api.openai.com/v1/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


def _resolve_candidate_models(provider):
    """Build ordered, deduplicated candidate model IDs for the active provider."""
    primary = (current_app.config.get("LLM_MODEL") or "").strip() or DEFAULT_PROVIDER_MODELS.get(provider, "")
    raw_fallbacks = current_app.config.get("LLM_FALLBACK_MODELS")
    if isinstance(raw_fallbacks, str) and raw_fallbacks.strip():
        if raw_fallbacks.strip().lower() == "none":
            fallbacks = []
        else:
            fallbacks = [m.strip() for m in raw_fallbacks.split(",") if m.strip()]
    elif isinstance(raw_fallbacks, (list, tuple)):
        fallbacks = [str(m).strip() for m in raw_fallbacks if str(m).strip()]
    else:
        fallbacks = list(DEFAULT_FALLBACK_MODELS.get(provider, ()))

    candidates = []
    for model in [primary, *fallbacks]:
        if model and model not in candidates:
            candidates.append(model)
    return candidates


def _call_gemini(model, api_key, system_prompt, user_prompt, json_mode=False, timeout=15):
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
        f":generateContent?key={api_key}"
    )
    generation_config = {"temperature": 0.1}
    if json_mode:
        generation_config["responseMimeType"] = "application/json"

    body = json.dumps(
        {
            "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
            "generationConfig": generation_config,
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    return raw["candidates"][0]["content"]["parts"][0]["text"].strip()


def _call_openai_compatible(url, model, api_key, system_prompt, user_prompt, json_mode=False, timeout=15):
    payload = {
        "model": model,
        "temperature": 0.1,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    return raw["choices"][0]["message"]["content"].strip()


def strip_json_fences(text):
    """Strip optional markdown code fences around JSON text returned by LLMs."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def generate_llm_response(system_prompt, user_prompt, json_mode=False, timeout=15):
    """Call configured LLM provider with automatic fallback models. Returns text or None."""
    provider = (current_app.config.get("LLM_PROVIDER") or "").strip().lower()
    api_key = (current_app.config.get("LLM_API_KEY") or "").strip()
    if not provider or not api_key:
        return None

    models = _resolve_candidate_models(provider)
    if not models:
        return None

    custom_base_url = (current_app.config.get("LLM_BASE_URL") or "").strip()
    compat_url = custom_base_url or OPENAI_COMPAT_CHAT_URLS.get(provider)

    for model in models:
        try:
            if provider == "gemini":
                text = _call_gemini(
                    model, api_key, system_prompt, user_prompt, json_mode=json_mode, timeout=timeout
                )
            elif compat_url:
                text = _call_openai_compatible(
                    compat_url,
                    model,
                    api_key,
                    system_prompt,
                    user_prompt,
                    json_mode=json_mode,
                    timeout=timeout,
                )
            else:
                return None

            if text:
                return text
        except urllib.error.HTTPError as exc:
            current_app.logger.warning(
                "LLM HTTP error for provider=%s model=%s status=%s",
                provider,
                model,
                exc.code,
            )
        except (urllib.error.URLError, KeyError, IndexError, ValueError, json.JSONDecodeError, TimeoutError) as exc:
            current_app.logger.warning(
                "LLM request failed for provider=%s model=%s (%s)",
                provider,
                model,
                type(exc).__name__,
            )

    return None
