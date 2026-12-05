import argparse
import os

from dotenv import load_dotenv

from config.app_cfg import load_config
from config.googleweb_cfg import load_googleweb_config
from config.fbm2m100_cfg import load_fbm2m100_config
from config.fbnllb200d600m_cfg import load_fbnllb200d600m_config
from config.madlad400_cfg import load_madlad400_config
from config.mbart50_cfg import load_mbart50_config
from config.llamacpp_cfg import load_llamacpp_config
from services.grpc_srv import serve


def _parse_args():
    p = argparse.ArgumentParser()
    # Defaults come from YTTRANS_BIND_HOST / YTTRANS_BIND_PORT (see config/app_cfg.py).
    # YTTRANS_HOST / YTTRANS_PORT are only the public address that is advertised to clients.
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    return p.parse_args()


def main():
    load_dotenv()
    args = _parse_args()

    cfg = load_config()

    engine = (cfg.get("engine") or "").lower()
    if engine == "googleweb":
        cfg.update(load_googleweb_config())
    if engine == "fbm2m100":
        cfg.update(load_fbm2m100_config())
    if engine == "fbnllb200d600m":
        cfg.update(load_fbnllb200d600m_config())
    if engine == "madlad400":
        cfg.update(load_madlad400_config())
    if engine == "mbart50":
        cfg.update(load_mbart50_config())
    if engine == "llamacpp":
        cfg.update(load_llamacpp_config())

    host = args.host or cfg.get("bind_host") or "0.0.0.0"
    port = args.port or cfg.get("bind_port") or 9095
    serve(cfg, host=host, port=int(port))


if __name__ == "__main__":
    main()