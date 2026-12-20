import asyncio
import logging
import time

from jobs.translate_job import (
    QUEUE_KEY,
    get_status,
    set_status,
    store_result,
    store_partial_result,
    is_cancelled,
    expire_job,
    fail_interrupted,
)
from services.providers.base_prv import build_provider
from utils.cue_ut import prepare as prepare_plan
from utils.time_ut import now_ms, now_iso_utc
from utils.markup_ut import protect_texts, unprotect_texts
from utils.vtt_ut import (
    extract_translatable_lines,
    inject_translated_lines,
    batch_translate_texts,
    translate_vtt,
    prepare_texts,
    restore_texts,
)


log = logging.getLogger("yttrans.worker_job")


class JobCancelled(Exception):
    pass


def _job_ttl(cfg):
    """How long a finished job (its status) stays in Redis."""
    try:
        v = int(cfg.get("job_ttl_sec") or 0)
    except Exception:
        v = 0
    return v if v >= 60 else 7 * 24 * 3600


def _compute_job_weight(src_vtt: str, num_langs: int) -> int:
    try:
        return int(len(src_vtt or "")) * int(num_langs or 0)
    except Exception:
        return 0


def _delay_for_job(weight: int, num_langs: int) -> float:
    delay = 0.25
    if num_langs >= 10:
        delay = 1.0
    if num_langs >= 20:
        delay = 1.8
    if weight >= 200_000:
        delay = max(delay, 1.5)
    if weight >= 500_000:
        delay = max(delay, 2.5)
    return delay


def _is_batch_delim_mismatch(err: Exception) -> bool:
    msg = str(err or "")
    return "delimiter split mismatch after translation" in msg


def _result_ttl(cfg):
    """How long a finished result waits in Redis for the application to fetch it (the application may be restarted meanwhile)."""
    try:
        v = int(cfg.get("result_ttl_sec") or 0)
    except Exception:
        v = 0
    return v if v >= 60 else 3 * 24 * 3600


def _fmt_eta(sec):
    sec = int(max(0, sec))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
    if sec >= 60:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec}s"


def _publish_partial(
    r,
    job_id,
    video_id,
    state,
    percent,
    message,
    target_langs,
    entries,
    failed_langs,
    fallback_langs,
    errors,
    engine,
    weight,
    ttl_sec=3600,
):
    try:
        ready_langs = [e.get("lang", "") for e in (entries or []) if (e.get("lang") or "").strip()]
        total_langs = len(target_langs or [])

        meta = {
            "engine": engine,
            "weight": weight,
            "failed_langs": list(failed_langs or []),
            "fallback_langs": list(fallback_langs or []),
            "errors": dict(errors or {}),
        }

        store_partial_result(
            r,
            job_id,
            {
                "job_id": job_id,
                "video_id": video_id,
                "state": state,
                "percent": int(percent or 0),
                "message": message or "",
                "ready_langs": ready_langs,
                "total_langs": int(total_langs),
                "meta": meta,
            },
            ttl_sec=ttl_sec,
        )
    except Exception:
        log.exception("job=%s video_id=%s partial_publish_failed", job_id, video_id)


async def run_workers(cfg, r, inmem_requests, stop_event):
    """
    inmem_requests: dict job_id -> {video_id, src_vtt, src_lang, target_langs, options}
    """
    max_parallel = int(cfg.get("max_parallel") or 1)
    sem = asyncio.Semaphore(max_parallel)
    provider = build_provider(cfg)

    # Warmup: load model at service startup (optional, <ENGINE>_WARMUP=1)
    try:
        engine_l = (cfg.get("engine") or "").lower()
        if int(cfg.get(f"{engine_l}_warmup", 0) or 0) == 1 and hasattr(provider, "warmup"):
            log.info("%s warmup: loading model...", engine_l)
            provider.warmup()
            log.info("%s warmup: done", engine_l)
    except Exception as e:
        log.warning("warmup failed: %s", str(e))

    try:
        dead = fail_interrupted(r)
        if dead:
            log.warning("%d job(s) that were running when the service stopped are marked as failed: %s", len(dead), ", ".join(dead))
    except Exception:
        log.exception("cannot check interrupted jobs")

    # pull from global config
    max_total_chars = int(cfg.get("max_total_chars") or 4500)

    # new: per-job language concurrency
    job_lang_parallelism = int(cfg.get("job_lang_parallelism") or 1)

    glue_enabled = int(cfg.get("glue_enabled", 1) or 0) == 1
    clean_enabled = int(cfg.get("clean_enabled", 1) or 0) == 1
    progress_step = max(1, int(cfg.get("progress_step") or 20))

    def _provider_max_concurrency() -> int:
        # providers may expose max_concurrency attribute (int)
        try:
            v = getattr(provider, "max_concurrency", None)
            if v is None:
                return 1
            return max(1, int(v))
        except Exception:
            return 1

    engine_l = (cfg.get("engine") or "").lower()
    keep_loaded = int(cfg.get(f"{engine_l}_keep_loaded", 1) or 0) == 1
    active = {"n": 0}

    async def one_job(job_id):
        # With <ENGINE>_KEEP_LOADED=0 the model is dropped from RAM when no job is running
        active["n"] += 1
        try:
            await _one_job(job_id)
        finally:
            active["n"] -= 1
            if active["n"] == 0 and not keep_loaded and hasattr(provider, "unload"):
                try:
                    await asyncio.get_running_loop().run_in_executor(None, provider.unload)
                except Exception:
                    log.exception("provider unload failed")

    def _finish(job_id):
        expire_job(r, job_id, _job_ttl(cfg))

    async def _one_job(job_id):
        async with sem:
            if is_cancelled(r, job_id):
                set_status(r, job_id, state="FAILED", percent=0, message="cancelled by operator", err="cancelled")
                _finish(job_id)
                return
            req = inmem_requests.get(job_id)
            if not req:
                set_status(
                    r,
                    job_id,
                    state="FAILED",
                    percent=0,
                    message="missing request payload",
                    err="missing_payload",
                )
                _finish(job_id)
                return

            video_id = req.get("video_id", "")
            src_vtt = req.get("src_vtt", "")
            src_lang = req.get("src_lang", "auto")
            target_langs = req.get("target_langs") or []
            options = req.get("options") or {}

            started = now_ms()
            engine = cfg.get("engine")

            log.info(
                "job=%s video_id=%s state=RUNNING engine=%s targets=%s",
                job_id,
                video_id,
                engine,
                target_langs,
            )
            set_status(
                r,
                job_id,
                state="RUNNING",
                percent=1,
                message="running",
                meta={"engine": engine, "started_at": now_iso_utc()},
            )

            entries = []
            total = max(1, len(target_langs))
            done = 0

            failed_langs = []
            errors = {}
            fallback_langs = []

            plan = None
            wrappers = None
            if glue_enabled or clean_enabled:
                try:
                    plan = prepare_plan(
                        src_vtt,
                        glue=glue_enabled,
                        clean=clean_enabled,
                        max_gap=float(cfg.get("glue_max_gap_sec") or 0.7),
                        max_chars=int(cfg.get("glue_max_chars") or 240),
                        max_cues=int(cfg.get("glue_max_cues") or 3),
                        multiline=bool(getattr(provider, "multiline", False)),
                    )
                except Exception:
                    log.exception("job=%s cue plan failed -> classic mode", job_id)
                    plan = None

            if plan is not None:
                base_lines, idxs = None, None
                texts = plan.texts
                log.info(
                    "job=%s video_id=%s cue plan: text_lines=%s translate_units=%s",
                    job_id, video_id, len(plan.units), len(texts),
                )
            else:
                base_lines, idxs, texts = extract_translatable_lines(src_vtt)
                # speaker spans like <c.spk1>..</c> are cut off before translation and restored after it
                idxs, texts, wrappers = prepare_texts(idxs, texts)
            # sub/superscripts, inline tags and emoji are protected for the translator and restored after it
            texts, markup_ctx = protect_texts(texts)
            src_has_trailing_nl = src_vtt.endswith("\n")

            weight = _compute_job_weight(src_vtt, len(target_langs))
            delay_sec = _delay_for_job(weight, len(target_langs))

            progressive_result = {
                "video_id": video_id,
                "default_lang": src_lang if src_lang and src_lang != "auto" else "auto",
                "entries": [],
                "meta": {
                    "source_lang": src_lang or "auto",
                    "engine": engine,
                    "options": options,
                    "started_at": now_iso_utc(),
                    "weight": weight,
                    "failed_langs": [],
                    "fallback_langs": [],
                    "errors": {},
                },
            }

            state_lock = asyncio.Lock()
            lang_frac = {}
            job_t0 = time.time()
            lang_info = {"last": ""}
            loop = asyncio.get_running_loop()

            def _compute_percent(done_count: int) -> int:
                partial = sum(v for k, v in lang_frac.items() if v < 1.0)
                return int(1 + ((done_count + partial) / total) * 98)

            def _compute_msg(done_count: int) -> str:
                msg = f"translated {done_count}/{total}"
                if failed_langs:
                    msg += f", failed={len(failed_langs)}"
                if fallback_langs:
                    msg += f", fallback={len(fallback_langs)}"
                return msg

            _publish_partial(
                r=r,
                job_id=job_id,
                video_id=video_id,
                state="RUNNING",
                percent=1,
                message="running",
                target_langs=target_langs,
                entries=entries,
                failed_langs=failed_langs,
                fallback_langs=fallback_langs,
                errors=errors,
                engine=engine,
                weight=weight,
            )

            # Effective per-job concurrency
            eff = min(
                max(1, job_lang_parallelism),
                max(1, _provider_max_concurrency()),
                max(1, len(target_langs)),
            )
            lang_sem = asyncio.Semaphore(eff)

            log.info(
                "job=%s video_id=%s lang_parallelism=%s provider_max_concurrency=%s effective=%s",
                job_id,
                video_id,
                job_lang_parallelism,
                _provider_max_concurrency(),
                eff,
            )

            def _check_cancel():
                if is_cancelled(r, job_id):
                    raise JobCancelled("cancelled by operator")

            async def translate_one_lang(lang: str):
                nonlocal done

                async with lang_sem:
                    _check_cancel()
                    lang_started = now_ms()
                    log.info(
                        "job=%s video_id=%s lang=%s state=TRANSLATING weight=%s delay_sec=%.2f max_total_chars=%s",
                        job_id,
                        video_id,
                        lang,
                        weight,
                        delay_sec,
                        max_total_chars,
                    )

                    try:
                        def _progress(done_items, total_items, eta_sec):
                            frac = (done_items / total_items) if total_items else 1.0
                            lang_frac[lang] = min(frac, 0.999)
                            # ETA for the whole job (all languages), not only for the current one
                            partial = sum(v for k, v in lang_frac.items() if v < 1.0)
                            overall = (done + partial) / total if total else 1.0
                            elapsed = time.time() - job_t0
                            eta_all = (elapsed / overall) * (1.0 - overall) if overall > 0.01 else eta_sec
                            msg = (
                                f"{lang}: {done_items}/{total_items} ({int(frac * 100)}%), "
                                f"all: {int(overall * 100)}%, left ~{_fmt_eta(eta_all)}"
                            )
                            lang_info["last"] = msg
                            try:
                                set_status(
                                    r,
                                    job_id,
                                    percent=_compute_percent(done),
                                    message=f"translated {done}/{total} | {msg}",
                                    meta={
                                        "engine": engine,
                                        "failed_langs": failed_langs,
                                        "fallback_langs": fallback_langs,
                                        "weight": weight,
                                        "lang": lang,
                                        "items_done": done_items,
                                        "items_total": total_items,
                                        "eta_sec": int(eta_all),
                                    },
                                )
                            except Exception:
                                log.exception("job=%s progress update failed", job_id)

                        def _translate_sync():
                            # Prefer provider-native batch if available
                            if hasattr(provider, "translate_batch"):
                                out = []
                                n_items = len(texts)
                                t0 = time.time()
                                for pos in range(0, n_items, progress_step):
                                    _check_cancel()
                                    part = texts[pos : pos + progress_step]
                                    out.extend(provider.translate_batch(texts=part, src_lang=src_lang, tgt_lang=lang))
                                    d = min(n_items, pos + len(part))
                                    el = time.time() - t0
                                    eta = (el / d) * (n_items - d) if d else 0
                                    log.info(
                                        "job=%s lang=%s progress %s/%s elapsed=%.0fs eta=%.0fs",
                                        job_id, lang, d, n_items, el, eta,
                                    )
                                    _progress(d, n_items, eta)
                                return out

                            def translate_block_sync(block_text):
                                _check_cancel()
                                return provider.translate(text=block_text, src_lang=src_lang, tgt_lang=lang)

                            return batch_translate_texts(
                                texts,
                                translate_block_sync,
                                max_total_chars=max_total_chars,
                            )

                        # heavy work goes to a thread: the event loop (queue, status) must stay alive
                        translated_texts = await loop.run_in_executor(None, _translate_sync)
                        def _retranslate_sync(pieces):
                            # lines whose inline tags the model dropped are translated piece by piece (see markup_ut)
                            if hasattr(provider, "translate_batch"):
                                return provider.translate_batch(texts=pieces, src_lang=src_lang, tgt_lang=lang)
                            return batch_translate_texts(
                                pieces,
                                lambda blk: provider.translate(text=blk, src_lang=src_lang, tgt_lang=lang),
                                max_total_chars=max_total_chars,
                            )

                        translated_texts = await loop.run_in_executor(
                            None, lambda: unprotect_texts(translated_texts, markup_ctx, _retranslate_sync)
                        )

                        if plan is not None:
                            vtt_body = plan.render(translated_texts, lang)
                        else:
                            translated_texts = restore_texts(translated_texts, wrappers)
                            vtt_body = inject_translated_lines(base_lines, idxs, translated_texts)
                        vtt_tgt = vtt_body + ("\n" if src_has_trailing_nl else "")

                        entry = {"lang": lang, "vtt": vtt_tgt}

                        async with state_lock:
                            entries.append(entry)
                            progressive_result["entries"].append(entry)
                            store_result(r, job_id, progressive_result, ttl_sec=_result_ttl(cfg))

                        took = now_ms() - lang_started
                        log.info(
                            "job=%s video_id=%s lang=%s state=OK mode=batch duration_ms=%s",
                            job_id,
                            video_id,
                            lang,
                            took,
                        )

                    except Exception as e:
                        if isinstance(e, JobCancelled):
                            raise
                        # fallback: line-by-line
                        if _is_batch_delim_mismatch(e):
                            log.warning(
                                "job=%s video_id=%s lang=%s batch_failed_delim_mismatch -> fallback=line_by_line err=%s",
                                job_id,
                                video_id,
                                lang,
                                str(e),
                            )
                        else:
                            log.warning(
                                "job=%s video_id=%s lang=%s batch_failed -> fallback=line_by_line err=%s",
                                job_id,
                                video_id,
                                lang,
                                str(e),
                            )

                        try:

                            def translate_line_sync(line):
                                _check_cancel()
                                return provider.translate(text=line, src_lang=src_lang, tgt_lang=lang)

                            vtt_tgt = translate_vtt(src_vtt, translate_line_sync)
                            entry = {"lang": lang, "vtt": vtt_tgt}

                            async with state_lock:
                                entries.append(entry)
                                fallback_langs.append(lang)

                                progressive_result["entries"].append(entry)
                                progressive_result["meta"]["fallback_langs"] = list(fallback_langs)
                                store_result(r, job_id, progressive_result, ttl_sec=_result_ttl(cfg))

                            took = now_ms() - lang_started
                            log.info(
                                "job=%s video_id=%s lang=%s state=OK mode=line_by_line duration_ms=%s",
                                job_id,
                                video_id,
                                lang,
                                took,
                            )

                        except Exception as e2:
                            if isinstance(e2, JobCancelled):
                                raise
                            took = now_ms() - lang_started
                            err_txt = str(e2)

                            async with state_lock:
                                failed_langs.append(lang)
                                errors[lang] = err_txt

                                progressive_result["meta"]["failed_langs"] = list(failed_langs)
                                progressive_result["meta"]["errors"] = dict(errors)
                                progressive_result["meta"]["fallback_langs"] = list(fallback_langs)
                                store_result(r, job_id, progressive_result, ttl_sec=_result_ttl(cfg))

                            log.warning(
                                "job=%s video_id=%s lang=%s state=FAILED duration_ms=%s err=%s",
                                job_id,
                                video_id,
                                lang,
                                took,
                                err_txt,
                            )

                    # update progress + partial publish
                    async with state_lock:
                        done += 1
                        lang_frac[lang] = 1.0
                        percent = _compute_percent(done)
                        msg = _compute_msg(done)

                        set_status(
                            r,
                            job_id,
                            percent=percent,
                            message=msg,
                            meta={
                                "engine": engine,
                                "failed_langs": failed_langs,
                                "fallback_langs": fallback_langs,
                                "weight": weight,
                            },
                        )

                        _publish_partial(
                            r=r,
                            job_id=job_id,
                            video_id=video_id,
                            state="RUNNING",
                            percent=percent,
                            message=msg,
                            target_langs=target_langs,
                            entries=entries,
                            failed_langs=failed_langs,
                            fallback_langs=fallback_langs,
                            errors=errors,
                            engine=engine,
                            weight=weight,
                        )

                    # pacing (per language)
                    await asyncio.sleep(delay_sec)

            try:
                tasks = [asyncio.create_task(translate_one_lang(lang)) for lang in target_langs]
                await asyncio.gather(*tasks)

                duration_ms = now_ms() - started

                result_obj = {
                    "video_id": video_id,
                    "default_lang": src_lang if src_lang and src_lang != "auto" else "auto",
                    "entries": entries,
                    "meta": {
                        "source_lang": src_lang or "auto",
                        "engine": engine,
                        "options": options,
                        "duration_ms": duration_ms,
                        "completed_at": now_iso_utc(),
                        "failed_langs": failed_langs,
                        "fallback_langs": fallback_langs,
                        "errors": errors,
                        "weight": weight,
                    },
                }
                store_result(r, job_id, result_obj, ttl_sec=_result_ttl(cfg))

                msg = "done"
                if failed_langs:
                    msg = f"done with failures: {len(failed_langs)}/{len(target_langs)}"

                set_status(
                    r,
                    job_id,
                    state="DONE",
                    percent=100,
                    message=msg,
                    meta={
                        "engine": engine,
                        "duration_ms": duration_ms,
                        "failed_langs": failed_langs,
                        "fallback_langs": fallback_langs,
                        "weight": weight,
                    },
                )

                _publish_partial(
                    r=r,
                    job_id=job_id,
                    video_id=video_id,
                    state="DONE",
                    percent=100,
                    message=msg,
                    target_langs=target_langs,
                    entries=entries,
                    failed_langs=failed_langs,
                    fallback_langs=fallback_langs,
                    errors=errors,
                    engine=engine,
                    weight=weight,
                )

                log.info(
                    "job=%s video_id=%s state=DONE duration_ms=%s ok_langs=%s failed_langs=%s fallback_langs=%s",
                    job_id,
                    video_id,
                    duration_ms,
                    len(entries),
                    len(failed_langs),
                    len(fallback_langs),
                )
                _finish(job_id)

            except Exception as e:
                if isinstance(e, JobCancelled):
                    log.warning("job=%s video_id=%s state=FAILED err=%s", job_id, video_id, e)
                else:
                    log.exception("job=%s video_id=%s state=FAILED err=%s", job_id, video_id, e)
                set_status(
                    r,
                    job_id,
                    state="FAILED",
                    percent=0,
                    message=str(e),
                    err=str(e),
                    meta={"engine": engine},
                )

                _publish_partial(
                    r=r,
                    job_id=job_id,
                    video_id=video_id,
                    state="FAILED",
                    percent=0,
                    message=str(e),
                    target_langs=target_langs,
                    entries=entries,
                    failed_langs=failed_langs,
                    fallback_langs=fallback_langs,
                    errors=errors,
                    engine=engine,
                    weight=weight,
                )
                _finish(job_id)

    loop = asyncio.get_running_loop()

    while not stop_event.is_set():

        def brpop():
            return r.brpop(QUEUE_KEY, timeout=1)

        item = await loop.run_in_executor(None, brpop)
        if not item:
            continue

        _q, job_id = item[0], item[1]
        st = get_status(r, job_id)
        if not st:
            continue

        asyncio.create_task(one_job(job_id))

    await asyncio.sleep(0.2)