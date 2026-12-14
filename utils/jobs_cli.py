"""
Job management for yttrans (works straight with Redis; the service may be running or stopped).

    python -m utils.jobs_cli list [--all]                 active jobs (and finished ones with --all)
    python -m utils.jobs_cli show JOB_ID
    python -m utils.jobs_cli cancel JOB_ID [JOB_ID ...]   QUEUED -> removed from the queue; RUNNING -> stopped within a few seconds
    python -m utils.jobs_cli cancel --all                 every active job
    python -m utils.jobs_cli delete JOB_ID [JOB_ID ...]   remove the job with its result data
    python -m utils.jobs_cli purge [--older-hours N]      remove all finished jobs (DONE/FAILED), by default every one

A RUNNING job that has not reported progress for --stale-min minutes (default 15) is "stale": nobody works on it
(the service was restarted); cancel/delete treat it as dead at once. Run it from the yttrans directory (it reads .env).
"""
import argparse
import datetime
import sys

from jobs.translate_job import QUEUE_KEY, get_status, partial_key, request_cancel, result_key, job_key, set_status

ACTIVE = ("QUEUED", "RUNNING")


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _age_min(iso):
    try:
        t = datetime.datetime.fromisoformat((iso or "").replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=datetime.timezone.utc)
        return (_now() - t).total_seconds() / 60.0
    except Exception:
        return None


def _fmt_age(m):
    if m is None:
        return "?"
    if m < 90:
        return "%dm" % m
    if m < 60 * 48:
        return "%dh%02dm" % (m // 60, m % 60)
    return "%dd" % (m // 1440)


def all_jobs(r):
    out = []
    for key in r.scan_iter(match="yttrans:job:*", count=500):
        jid = key.split("yttrans:job:", 1)[1]
        st = get_status(r, jid)
        if st:
            st["cancel"] = (r.hget(key, "cancel") or "") == "1"
            out.append(st)
    out.sort(key=lambda s: s.get("created_at") or "")
    return out


def is_stale(st, stale_min):
    if (st.get("state") or "").upper() != "RUNNING":
        return False
    a = _age_min(st.get("updated_at"))
    return a is not None and a > stale_min


def drop(r, job_id):
    """Remove the job and everything stored for it."""
    r.lrem(QUEUE_KEY, 0, job_id)
    r.delete(job_key(job_id), result_key(job_id), partial_key(job_id))


def cmd_list(r, a):
    rows = [s for s in all_jobs(r) if a.all or (s["state"] or "").upper() in ACTIVE]
    if not rows:
        print("no jobs" if a.all else "no active jobs (use --all to see finished ones)")
        return 0
    print("%-36s  %-8s %4s  %-14s %-5s %-6s %s" % ("JOB", "STATE", "%", "VIDEO", "AGE", "IDLE", "MESSAGE"))
    for s in rows:
        flag = s["state"] + ("*" if is_stale(s, a.stale_min) else "") + ("!" if s.get("cancel") else "")
        print("%-36s  %-8s %3d%%  %-14s %-5s %-6s %s" % (
            s["job_id"], flag, s["percent"], (s["video_id"] or "")[:14], _fmt_age(_age_min(s["created_at"])),
            _fmt_age(_age_min(s["updated_at"])), (s["message"] or "")[:70]))
    print("* = stale (RUNNING, no progress for %d min: nobody works on it), ! = cancel requested" % a.stale_min)
    return 0


def cmd_show(r, a):
    s = get_status(r, a.job_id)
    if not s:
        print("job not found")
        return 1
    for k in ("job_id", "video_id", "state", "percent", "engine", "src_lang", "target_langs", "created_at", "updated_at", "message", "err"):
        print("%-12s %s" % (k, s.get(k)))
    print("%-12s %s" % ("meta", s.get("meta")))
    print("%-12s %s" % ("result", "stored" if r.exists(result_key(a.job_id)) else "none"))
    return 0


def _cancel_one(r, s, stale_min):
    jid, state = s["job_id"], (s["state"] or "").upper()
    if state == "QUEUED":
        r.lrem(QUEUE_KEY, 0, jid)
        request_cancel(r, jid)      # also stops it if it has just been taken from the queue
        set_status(r, jid, state="FAILED", percent=0, message="cancelled by operator", err="cancelled")
        return "removed from the queue"
    if state == "RUNNING":
        if is_stale(s, stale_min):
            set_status(r, jid, state="FAILED", message="cancelled by operator (it was stale)", err="cancelled")
            return "stale job marked as failed"
        request_cancel(r, jid)
        return "cancel requested, it stops within a few seconds"
    return "already finished (%s)" % state


def cmd_cancel(r, a):
    if a.all:
        targets = [s for s in all_jobs(r) if (s["state"] or "").upper() in ACTIVE]
    else:
        targets = []
        for jid in a.job_ids:
            s = get_status(r, jid)
            if not s:
                print("%s: not found" % jid)
                continue
            targets.append(s)
    for s in targets:
        print("%s: %s" % (s["job_id"], _cancel_one(r, s, a.stale_min)))
    if not targets:
        print("nothing to cancel")
    return 0


def cmd_delete(r, a):
    for jid in a.job_ids:
        s = get_status(r, jid)
        if not s:
            print("%s: not found" % jid)
            continue
        if (s["state"] or "").upper() in ACTIVE and not is_stale(s, a.stale_min) and not a.force:
            print("%s: it is active; cancel it first (or use --force, a running job then fails on its next step)" % jid)
            continue
        request_cancel(r, jid)      # a running job (with --force) notices it
        drop(r, jid)
        print("%s: deleted" % jid)
    return 0


def cmd_purge(r, a):
    n = 0
    for s in all_jobs(r):
        st = (s["state"] or "").upper()
        if st in ACTIVE and not is_stale(s, a.stale_min):
            continue
        age = _age_min(s["updated_at"])
        if a.older_hours and (age is None or age < a.older_hours * 60):
            continue
        drop(r, s["job_id"])
        n += 1
    print("deleted %d job(s)" % n)
    return 0


def main(argv=None):
    from dotenv import load_dotenv
    from config.app_cfg import load_config
    from utils.redis_ut import redis_client

    p = argparse.ArgumentParser(prog="python -m utils.jobs_cli", description="yttrans job management")
    p.add_argument("--stale-min", type=int, default=15, help="a RUNNING job without progress this long is considered dead")
    sp = p.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("list"); s.add_argument("--all", action="store_true"); s.set_defaults(fn=cmd_list)
    s = sp.add_parser("show"); s.add_argument("job_id"); s.set_defaults(fn=cmd_show)
    s = sp.add_parser("cancel"); s.add_argument("job_ids", nargs="*"); s.add_argument("--all", action="store_true"); s.set_defaults(fn=cmd_cancel)
    s = sp.add_parser("delete"); s.add_argument("job_ids", nargs="+"); s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_delete)
    s = sp.add_parser("purge"); s.add_argument("--older-hours", type=float, default=0.0); s.set_defaults(fn=cmd_purge)
    a = p.parse_args(argv)
    if a.cmd == "cancel" and not a.all and not a.job_ids:
        p.error("give job ids or --all")

    load_dotenv()
    cfg = load_config()
    r = redis_client(cfg["redis_url"])
    return a.fn(r, a)


if __name__ == "__main__":
    sys.exit(main())
