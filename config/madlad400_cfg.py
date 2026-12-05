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


def load_madlad400_config():
    """
    Local transformers-based MADLAD-400 provider (T5 seq2seq).

    Env:
      MADLAD400_MODEL            (default: google/madlad400-3b-mt)
      MADLAD400_DEVICE           (default: cpu)
      MADLAD400_DTYPE            (default: float32; bfloat16 = half of RAM; int8 = dynamic quantization, ~4x less RAM)
      MADLAD400_TORCH_THREADS    (default: 0 => torch default = all cores)
      MADLAD400_BATCH_SIZE       (default: 4)
      MADLAD400_MAX_INPUT_TOKENS (default: 512)
      MADLAD400_MAX_NEW_TOKENS   (default: 256)
      MADLAD400_NUM_BEAMS        (default: 1)
      MADLAD400_WARMUP           (default: 0/1)
      MADLAD400_KEEP_LOADED      (default: 1; 0 = unload the model from RAM when no job is running)
      MADLAD400_MAX_CONCURRENCY  (default: 1)
    """
    return {
        "madlad400_model": _env("MADLAD400_MODEL", "google/madlad400-3b-mt"),
        "madlad400_device": _env("MADLAD400_DEVICE", "cpu"),
        "madlad400_dtype": _env("MADLAD400_DTYPE", "float32").lower(),
        "madlad400_torch_threads": _env_int("MADLAD400_TORCH_THREADS", 0),
        "madlad400_batch_size": _env_int("MADLAD400_BATCH_SIZE", 4),
        "madlad400_max_input_tokens": _env_int("MADLAD400_MAX_INPUT_TOKENS", 512),
        "madlad400_max_new_tokens": _env_int("MADLAD400_MAX_NEW_TOKENS", 256),
        "madlad400_num_beams": _env_int("MADLAD400_NUM_BEAMS", 1),
        "madlad400_warmup": _env_int("MADLAD400_WARMUP", 0),
        "madlad400_keep_loaded": _env_int("MADLAD400_KEEP_LOADED", 1),
        "madlad400_max_concurrency": _env_int("MADLAD400_MAX_CONCURRENCY", 1),
    }
