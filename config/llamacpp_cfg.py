import os


def _env(name, default=""):
    v = os.getenv(name)
    if v is None or v == "":
        return default
    return v


def _env_int(name, default):
    v = os.getenv(name)
    if v is None or v == "":
        return int(default)
    return int(v)


def _env_float(name, default):
    v = os.getenv(name)
    if v is None or v == "":
        return float(default)
    return float(v)


def load_llamacpp_config():
    """
    LLM translator through an OpenAI-compatible HTTP server (llama.cpp `llama-server`).
    The model (Qwen, Gemma, ...) is whatever that server has loaded; this service only talks to it.

    Env:
      LLAMACPP_URL             (default: http://127.0.0.1:8080)
      LLAMACPP_MODEL           (default: "" => whatever the server runs; used as the model name in requests)
      LLAMACPP_API_KEY         (default: empty)
      LLAMACPP_TIMEOUT_SEC     (default: 300 per request)
      LLAMACPP_TEMPERATURE     (default: 0.2)
      LLAMACPP_MAX_NEW_TOKENS  (default: 256)
      LLAMACPP_CONTEXT_CUES    (default: 2 neighbour lines before/after given to the model as context)
      LLAMACPP_SYSTEM_PROMPT   (default: built-in translator prompt)
      LLAMACPP_WARMUP          (default: 0/1)
      LLAMACPP_MAX_CONCURRENCY (default: 1)
    """
    return {
        "llamacpp_url": _env("LLAMACPP_URL", "http://127.0.0.1:8080"),
        "llamacpp_model": _env("LLAMACPP_MODEL", ""),
        "llamacpp_api_key": _env("LLAMACPP_API_KEY", ""),
        "llamacpp_timeout_sec": _env_int("LLAMACPP_TIMEOUT_SEC", 300),
        "llamacpp_temperature": _env_float("LLAMACPP_TEMPERATURE", 0.2),
        "llamacpp_max_new_tokens": _env_int("LLAMACPP_MAX_NEW_TOKENS", 256),
        "llamacpp_context_cues": _env_int("LLAMACPP_CONTEXT_CUES", 2),
        "llamacpp_system_prompt": _env("LLAMACPP_SYSTEM_PROMPT", ""),
        "llamacpp_warmup": _env_int("LLAMACPP_WARMUP", 0),
        "llamacpp_max_concurrency": _env_int("LLAMACPP_MAX_CONCURRENCY", 1),
    }
