import os
import socket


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


def _env_list(name, default_csv):
    csv = _env(name, default_csv)
    items = []
    for x in csv.split(","):
        x = x.strip()
        if x:
            items.append(x)
    return items


def load_config():
    hostname = socket.gethostname()

    # Bind addr (server listen address). Only BIND_* controls this.
    bind_host = _env("YTTRANS_BIND_HOST", "0.0.0.0")
    bind_port = _env_int("YTTRANS_BIND_PORT", 9095)

    # Public/advertise addr (what clients should connect to).
    # These names are now reserved for PUBLIC endpoint only.
    public_host = _env("YTTRANS_HOST", "").strip()
    public_port = _env_int("YTTRANS_PORT", bind_port)

    # If public host not set, do NOT guess docker-internal IPs (172.*).
    # Better to return nothing than return a wrong address.
    if public_host in ("0.0.0.0", "127.0.0.1", "localhost"):
        public_host = ""

    # IMPORTANT: default instance_id should match other services (often hostname)
    instance_id = _env("INSTANCE_ID", hostname)

    engine = _env("YTTRANS_ENGINE", "dummy")
    langs = _env_list("YTTRANS_LANGS", "")

    timeout_sec = _env_int("YTTRANS_TIMEOUT_SEC", 60)
    max_parallel = _env_int("YTTRANS_MAX_PARALLEL", 2)
    redis_url = _env("YTTRANS_QUEUE_REDIS_URL", "redis://localhost:6379/0")
    # how long a finished result waits in Redis until the application fetches it (one-shot); default 3 days
    result_ttl_sec = _env_int("YTTRANS_RESULT_TTL_SEC", 3 * 24 * 3600)
    job_ttl_sec = _env_int("YTTRANS_JOB_TTL_SEC", 7 * 24 * 3600)
    # keep the result in Redis after the application has fetched it (until result_ttl_sec): if the application dies
    # between fetching and saving the files (power loss, crash), the result can be fetched again
    keep_result_after_fetch = _env("YTTRANS_KEEP_RESULT_AFTER_FETCH", "true").strip().lower() in ("1", "true", "yes", "on")

    max_total_chars = _env_int("YTTRANS_MAXTOTALCHARS", 4500)

    auth_token = _env("AUTH_TOKEN", "")
    log_level = _env("LOG_LEVEL", "info")

    build_hash = _env("BUILD_HASH", "dev")
    build_time = _env("BUILD_TIME", "")

    job_lang_parallelism = _env_int("JOB_LANG_PARALLELISM", 1)

    # Cue preparation (see utils/cue_ut.py)
    glue_enabled = _env_int("YTTRANS_GLUE_ENABLED", 1)
    glue_max_gap_sec = _env_float("YTTRANS_GLUE_MAX_GAP_SEC", 0.7)
    glue_max_chars = _env_int("YTTRANS_GLUE_MAX_CHARS", 240)
    glue_max_cues = _env_int("YTTRANS_GLUE_MAX_CUES", 3)
    clean_enabled = _env_int("YTTRANS_CLEAN_ENABLED", 1)

    # Progress is published after every N translated units (status message, logs)
    progress_step = _env_int("YTTRANS_PROGRESS_STEP", 20)

    return {
        "app_name": "YurTube Caption Translate Service",
        "instance_id": instance_id,
        "hostname": hostname,
        "engine": engine,
        "langs": langs,
        "default_source_lang": "auto",
        "timeout_sec": timeout_sec,
        "max_parallel": max_parallel,
        "job_lang_parallelism": job_lang_parallelism,
        "glue_enabled": glue_enabled,
        "glue_max_gap_sec": glue_max_gap_sec,
        "glue_max_chars": glue_max_chars,
        "glue_max_cues": glue_max_cues,
        "clean_enabled": clean_enabled,
        "progress_step": progress_step,
        "redis_url": redis_url,
        "result_ttl_sec": result_ttl_sec,
        "job_ttl_sec": job_ttl_sec,
        "keep_result_after_fetch": keep_result_after_fetch,
        "max_total_chars": max_total_chars,
        "auth_token": auth_token,
        "log_level": log_level,
        "build_hash": build_hash,
        "build_time": build_time,
        "version": "0.1.0",
        # bind/listen
        "bind_host": bind_host,
        "bind_port": bind_port,
        "bind_addr": f"{bind_host}:{bind_port}",
        # public/advertise
        "advertise_host": public_host,
        "advertise_port": public_port,
    }