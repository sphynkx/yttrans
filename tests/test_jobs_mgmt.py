import asyncio
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
fakeredis = pytest.importorskip("fakeredis")

from jobs import worker_job as W  # noqa: E402
from jobs.translate_job import QUEUE_KEY, create_job, get_status, job_key, request_cancel, result_key, set_status  # noqa: E402
from utils import jobs_cli as CLI  # noqa: E402

VTT = "WEBVTT\n\n" + "".join("%d\n00:00:%02d.000 --> 00:00:%02d.800\nLine number %d\n\n" % (i, i, i, i) for i in range(1, 9))


def R():
    return fakeredis.FakeRedis(decode_responses=True)


class Prov:
    max_concurrency = 1

    def __init__(self, delay=0.0):
        self.delay, self.calls = delay, 0

    def translate_batch(self, texts, src_lang, tgt_lang):
        self.calls += 1
        time.sleep(self.delay)
        return [t.upper() for t in texts]

    def translate(self, text, src_lang, tgt_lang):
        return self.translate_batch([text], src_lang, tgt_lang)[0]


def run_job(monkeypatch, r, prov, langs, cancel_after_calls=None, req_extra=None):
    monkeypatch.setattr(W, "build_provider", lambda cfg: prov)
    cfg = {"engine": "fake", "max_parallel": 1, "progress_step": 2, "glue_enabled": 0, "clean_enabled": 0, "job_lang_parallelism": 1,
           "job_ttl_sec": 600}
    inmem = {}
    jid = create_job(r, "vid", "fake", langs, "en")
    inmem[jid] = {"video_id": "vid", "src_vtt": VTT, "src_lang": "en", "target_langs": langs, "options": {}}

    pending = {"n": cancel_after_calls}

    async def main():
        stop = asyncio.Event()
        t = asyncio.create_task(W.run_workers(cfg, r, inmem, stop))
        for _ in range(400):
            await asyncio.sleep(0.05)
            if pending["n"] and prov.calls >= pending["n"]:
                request_cancel(r, jid)
                pending["n"] = None
            if get_status(r, jid)["state"] in ("DONE", "FAILED"):
                break
        stop.set()
        await asyncio.wait_for(t, 5)

    asyncio.run(main())
    return jid


def test_job_done_expires(monkeypatch):
    r = R()
    jid = run_job(monkeypatch, r, Prov(), ["de"])
    assert get_status(r, jid)["state"] == "DONE"
    assert 0 < r.ttl(job_key(jid)) <= 600
    assert r.exists(result_key(jid))


def test_running_job_can_be_cancelled(monkeypatch):
    r = R()
    prov = Prov(delay=0.15)
    jid = run_job(monkeypatch, r, prov, ["de", "fr", "es"], cancel_after_calls=1)
    st = get_status(r, jid)
    assert st["state"] == "FAILED" and st["err"] == "cancelled by operator"
    assert prov.calls < 6          # 3 languages x 4 portions would be 12 calls
    assert r.ttl(job_key(jid)) > 0


def test_service_start_fails_jobs_of_the_dead_process(monkeypatch):
    r = R()
    old = create_job(r, "v", "fake", ["de"], "en")
    r.lrem(QUEUE_KEY, 0, old)
    set_status(r, old, state="RUNNING")
    jid = run_job(monkeypatch, r, Prov(), ["de"])
    assert get_status(r, jid)["state"] == "DONE"
    s = get_status(r, old)
    assert s["state"] == "FAILED" and s["err"] == "interrupted"


def test_queued_job_cancelled_before_start(monkeypatch):
    r = R()
    jid = create_job(r, "v", "fake", ["de"], "en")
    request_cancel(r, jid)
    monkeypatch.setattr(W, "build_provider", lambda cfg: Prov())
    inmem = {jid: {"video_id": "v", "src_vtt": VTT, "src_lang": "en", "target_langs": ["de"], "options": {}}}

    async def main():
        stop = asyncio.Event()
        t = asyncio.create_task(W.run_workers({"engine": "fake", "max_parallel": 1}, r, inmem, stop))
        await asyncio.sleep(1.5)
        stop.set()
        await asyncio.wait_for(t, 5)
    asyncio.run(main())
    assert get_status(r, jid)["err"] == "cancelled"


def _cli(r, *argv):
    class A:  # noqa
        pass
    import argparse
    ns = argparse.Namespace(stale_min=15, all=False, job_ids=[], force=False, older_hours=0.0, job_id="")
    for k, v in argv[1].items():
        setattr(ns, k, v)
    return getattr(CLI, "cmd_" + argv[0])(r, ns)


def test_cli_cancel_delete_purge(capsys):
    r = R()
    q = create_job(r, "v1", "fake", ["de"], "en")                    # QUEUED
    run = create_job(r, "v2", "fake", ["de"], "en"); r.lrem(QUEUE_KEY, 0, run); set_status(r, run, state="RUNNING", percent=40)
    stale = create_job(r, "v3", "fake", ["de"], "en"); r.lrem(QUEUE_KEY, 0, stale)
    r.hset(job_key(stale), mapping={"state": "RUNNING", "updated_at": "2020-01-01T00:00:00Z"})
    done = create_job(r, "v4", "fake", ["de"], "en"); r.lrem(QUEUE_KEY, 0, done); set_status(r, done, state="DONE", percent=100)
    r.set(result_key(done), "{}")

    _cli(r, "list", {"all": True})
    out = capsys.readouterr().out
    assert q in out and stale in out and "stale" in out

    _cli(r, "cancel", {"job_ids": [q, run, stale]})
    assert get_status(r, q)["state"] == "FAILED" and r.llen(QUEUE_KEY) == 0
    assert r.hget(job_key(run), "cancel") == "1" and get_status(r, run)["state"] == "RUNNING"   # the worker stops it
    assert get_status(r, stale)["state"] == "FAILED"

    _cli(r, "delete", {"job_ids": [run]})                              # active: refused
    assert get_status(r, run) is not None
    _cli(r, "delete", {"job_ids": [run], "force": True})
    assert get_status(r, run) is None

    _cli(r, "purge", {})
    assert r.keys("yttrans:*") == []


def test_inference_lock_serializes_the_nllb_provider():
    pytest.importorskip("pycountry")
    from services.providers.fbnllb200d600m_prv import Fbnllb200d600mProvider
    p = Fbnllb200d600mProvider({})
    p._ensure_loaded = lambda: None
    state = {"now": 0, "max": 0}
    mu = threading.Lock()

    def slow(texts, s, t):
        with mu:
            state["now"] += 1; state["max"] = max(state["max"], state["now"])
        time.sleep(0.05)
        with mu:
            state["now"] -= 1
        return texts
    p._translate_batch_locked = slow
    ts = [threading.Thread(target=p.translate_batch, args=(["a"], "en", "de")) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert state["max"] == 1
