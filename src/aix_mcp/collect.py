"""Live collection over SSH through the forced-command dispatcher (v0.2).

This runs as a scheduled job on the management tier (cron, AAP, or by hand), never as an
MCP tool: the MCP server keeps holding no keys and only reads the evidence directory.

For every host it asks the dispatcher for:
  version          -> host name used for the evidence folder
  storage [quick]  -> one .kh file; older runs move to <host>/history (kept --keep-days,
                      one per day after 24 h) for aix_changes
  perf list / perf day YYMMDD -> nmon-format CSV per day (only days not already stored,
                                 plus today, which is still growing)
OpenSSH does the transport, with BatchMode and strict host key checking, so it uses your
existing known_hosts and key management.

Protecting slow or hung hosts (a host thrashing on paging space, a hung NFS mount):
* every request has a hard timeout, and each host has a total time budget;
* after the first timeout or connection failure the host is left alone for this run
  (no further requests that would start more processes on a struggling system);
* a host that keeps failing is backed off: retried after 10 min, 20, 40 ... up to 4 h.
  Collecting a single host by hand ignores the back-off;
* a multi-host run takes a lock, so a slow cycle and the next scheduled one never overlap.

Every run is logged in <evidence>/_logs/collect.jsonl (who ran it, from where, which hosts,
what was stored, what failed), and the estate status (green/amber/red) is refreshed.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import socket
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .records import HISTORY_DIR, STORAGE_NAME_RE

_TARGET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.:_-]{0,252}$")  # never starts with '-'
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DAY_RE = re.compile(r"^\d{6}$")

RC_TIMEOUT = 124      # our own code for "no answer in time"
RC_SSH_FAILED = 255   # OpenSSH: could not connect or authenticate
BACKOFF_BASE = 600    # seconds before the first retry of a failing host
BACKOFF_MAX = 4 * 3600
LOCK_STALE = 2 * 3600
DEFAULT_KEEP_DAYS = 14  # history of older runs; clients usually ask for 7 or 14


class CollectLocked(RuntimeError):
    """Another collection run holds the lock."""


@dataclass
class SshConfig:
    user: str = "aixmcp"
    key: str | None = None
    known_hosts: str | None = None
    ssh: str | list[str] = "ssh"
    connect_timeout: int = 10
    verb_timeout: int = 180
    host_budget: int = 300
    port: int | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime | None = None) -> str:
    return (t or _now()).isoformat(timespec="seconds")


def who() -> str:
    """user@machine that runs this process, for the logs."""
    try:
        user = getpass.getuser()
    except Exception:
        user = "unknown"
    return f"{user}@{socket.gethostname()}"


def _write_atomic(path: Path, data: bytes) -> None:
    """Readers (the MCP server) never see a half-written file."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _ts(collected_at: str) -> datetime:
    return datetime.strptime(collected_at, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def rotate(hdir: Path, keep_days: int, now: datetime | None = None) -> dict[str, int]:
    """Keep only the newest storage run in ``hdir``; older runs go to ``hdir/history``.

    History keeps every run of the last 24 hours, then the newest run of each UTC day,
    and nothing older than ``keep_days`` (0 keeps everything). Every step renames or
    deletes one whole file, so the MCP server never sees a half-written or missing run:
    the new run is already in place (atomic write) before the previous one moves.
    """
    now = now or _now()
    runs = sorted((m["ts"], p) for p in hdir.glob("*_storage_*.kh")
                  if (m := STORAGE_NAME_RE.match(p.name)))
    hist = hdir / HISTORY_DIR
    moved = removed = 0
    for _, p in runs[:-1]:
        hist.mkdir(exist_ok=True)
        try:
            os.replace(p, hist / p.name)  # same filesystem: atomic rename
            moved += 1
        except FileNotFoundError:
            pass  # a parallel single-host run already moved it
    if keep_days > 0 and hist.is_dir():
        kept_day: set[str] = set()
        hist_runs = sorted(((m["ts"], p) for p in hist.glob("*.kh")
                            if (m := STORAGE_NAME_RE.match(p.name))), reverse=True)
        for ts, p in hist_runs:  # newest first
            age = now - _ts(ts)
            drop = age > timedelta(days=keep_days) or (
                age > timedelta(hours=24) and ts[:8] in kept_day)
            kept_day.add(ts[:8])
            if drop:
                p.unlink(missing_ok=True)
                removed += 1
    return {"moved_to_history": moved, "history_removed": removed}


def prune_perf(pdir: Path, keep_days: int, now: datetime | None = None) -> int:
    """Delete daily performance files older than ``keep_days`` (0 keeps everything)."""
    if keep_days <= 0 or not pdir.is_dir():
        return 0
    oldest = ((now or _now()) - timedelta(days=keep_days)).strftime("%y%m%d")
    removed = 0
    for p in pdir.glob("*.nmon.csv"):
        m = re.search(r"_(\d{6})\.nmon\.csv$", p.name)
        if m and m.group(1) < oldest:
            p.unlink(missing_ok=True)
            removed += 1
    return removed


def _append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")


def ssh_verb(cfg: SshConfig, target: str, verb: str,
             timeout: float | None = None) -> tuple[int, bytes, str]:
    if not _TARGET_RE.match(target):
        raise ValueError(f"bad target {target!r}")
    cmd = (list(cfg.ssh) if isinstance(cfg.ssh, list) else [cfg.ssh]) + [
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", f"ConnectTimeout={cfg.connect_timeout}",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
        "-o", "ClearAllForwardings=yes", "-C", "-T"]
    if cfg.key:
        cmd += ["-i", cfg.key, "-o", "IdentitiesOnly=yes"]
    if cfg.known_hosts:
        cmd += ["-o", f"UserKnownHostsFile={cfg.known_hosts}"]
    if cfg.port:
        cmd += ["-p", str(cfg.port)]
    cmd += [f"{cfg.user}@{target}", verb]
    tmo = cfg.verb_timeout if timeout is None else max(1.0, min(timeout, cfg.verb_timeout))
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=tmo, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return RC_TIMEOUT, b"", f"timeout after {tmo:.0f}s"
    return p.returncode, p.stdout, p.stderr.decode(errors="replace").strip()[:300]


def collect_host(cfg: SshConfig, target: str, evidence: Path, quick: bool = False,
                 perf_days: int = 7, storage: bool = True,
                 keep_days: int = DEFAULT_KEEP_DAYS) -> dict[str, Any]:
    """Pull one host. Stops at the first timeout or connection failure."""
    t0 = time.monotonic()
    deadline = t0 + cfg.host_budget
    res: dict[str, Any] = {"target": target, "host": None, "storage": None,
                           "perf_days": [], "errors": [], "stopped": None, "history": None}

    def call(verb: str) -> tuple[int, bytes, str] | None:
        left = deadline - time.monotonic()
        if left < 1:
            res["stopped"] = f"host budget of {cfg.host_budget}s used up before '{verb}'"
            return None
        rc, out, err = ssh_verb(cfg, target, verb, timeout=left)
        if rc in (RC_TIMEOUT, RC_SSH_FAILED):
            res["errors"].append(f"{verb}: rc={rc} {err}")
            kind = "timeout" if rc == RC_TIMEOUT else "ssh failure"
            res["stopped"] = (f"stopped after '{verb}' ({kind}); "
                              "no further requests to this host in this run")
            return None
        return rc, out, err

    def finish() -> dict[str, Any]:
        res["secs"] = round(time.monotonic() - t0, 1)
        if res["host"] is None or (storage and res["storage"] is None and res["stopped"]):
            res["status"] = "failed"
        elif res["errors"] or res["stopped"]:
            res["status"] = "partial"
        else:
            res["status"] = "ok"
        return res

    r = call("version")
    if r is None:
        return finish()
    rc, out, err = r
    if rc != 0:
        res["errors"].append(f"version: rc={rc} {err}")
        return finish()
    info = dict(line.split(" ", 1) for line in out.decode(errors="replace").splitlines()
                if " " in line)
    host = info.get("host", "").strip()
    if not _NAME_RE.match(host):
        host = re.sub(r"[^A-Za-z0-9._-]", "_", target)[:64]
    res["host"] = host
    hdir = evidence / host
    hdir.mkdir(parents=True, exist_ok=True)

    if storage:
        r = call("storage quick" if quick else "storage")
        if r is None:
            return finish()
        rc, out, err = r
        text = out.decode(errors="replace")
        m = re.search(r"^H\|collected_at\|(\d{8}T\d{6}Z)$", text, re.M)
        if rc == 0 and m and "\nH|host|" in "\n" + text:
            f = hdir / f"{host}_storage_{m.group(1)}.kh"
            _write_atomic(f, text.encode("utf-8"))
            res["storage"] = f.name
            res["history"] = rotate(hdir, keep_days)
        else:
            res["errors"].append(f"storage: rc={rc} {err or 'no records'}")

    if perf_days > 0:
        r = call("perf list")
        if r is None:
            return finish()
        rc, out, err = r
        if rc != 0:
            res["errors"].append(f"perf list: rc={rc} {err}")
        else:
            days = sorted({ln.split("|")[0] for ln in out.decode().splitlines()
                           if _DAY_RE.match(ln.split("|")[0])})[-perf_days:]
            pdir = hdir / "perf"
            pdir.mkdir(exist_ok=True)
            today = _now().strftime("%y%m%d")
            for d in days:
                f = pdir / f"{host}_{d}.nmon.csv"
                if f.exists() and d < today and d != days[-1]:
                    continue  # complete day already stored
                r = call(f"perf day {d}")
                if r is None:
                    break
                rc, out, err = r
                if rc == 0 and b"ZZZZ," in out:
                    _write_atomic(f, out)
                    res["perf_days"].append(d)
                else:
                    res["errors"].append(f"perf day {d}: rc={rc} {err}")
            prune_perf(pdir, max(keep_days, perf_days) if keep_days > 0 else 0)
    return finish()


def read_targets(items: list[str]) -> list[str]:
    out = []
    for it in items:
        p = Path(it)
        lines = p.read_text().splitlines() if p.is_file() else [it]
        for ln in lines:
            ln = ln.split("#", 1)[0].strip()
            if not ln:
                continue
            if not _TARGET_RE.match(ln):
                raise ValueError(f"bad target {ln!r}")
            out.append(ln)
    return out


# ------------------------------------------------------------------ run lock and state

def state_path(evidence: Path) -> Path:
    return evidence / "_state" / "collect_state.json"


def load_state(evidence: Path) -> dict[str, dict[str, Any]]:
    try:
        return json.loads(state_path(evidence).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


class _Lock:
    def __init__(self, evidence: Path, run_id: str):
        self.path = evidence / "_state" / "collect.lock"
        self.run_id = run_id

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps({"run_id": self.run_id, "by": who(), "pid": os.getpid(),
                           "started": _iso()}).encode()
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    continue
                if age < LOCK_STALE:
                    held = self.path.read_text(encoding="utf-8", errors="replace")[:300]
                    raise CollectLocked(f"another collection run is in progress: {held}")
                self.path.unlink(missing_ok=True)  # left behind by a crashed run
                continue
            with os.fdopen(fd, "wb") as f:
                f.write(body)
            return self
        raise CollectLocked("could not take the collection lock")

    def __exit__(self, *exc):
        self.path.unlink(missing_ok=True)


def _backoff_until(st: dict[str, Any]) -> float:
    fails = int(st.get("fails", 0))
    if fails <= 0:
        return 0.0
    wait = min(BACKOFF_BASE * 2 ** (fails - 1), BACKOFF_MAX)
    return float(st.get("last_attempt_epoch", 0)) + wait


def collect(cfg: SshConfig, targets: list[str], evidence: Path, parallel: int = 16,
            quick: bool = False, perf_days: int = 7, storage: bool = True,
            backoff: bool | None = None, status: bool = True,
            keep_days: int = DEFAULT_KEEP_DAYS) -> list[dict[str, Any]]:
    """Collect from targets in parallel. backoff=None: on for multi-host runs, off for
    a single host (an engineer refreshing one host by hand)."""
    evidence.mkdir(parents=True, exist_ok=True)
    multi = len(targets) > 1
    backoff = multi if backoff is None else backoff
    run_id = uuid.uuid4().hex[:12]
    started = _now()

    def body() -> list[dict[str, Any]]:
        state = load_state(evidence)
        now = time.time()
        todo, skipped = [], []
        for t in targets:
            st = state.get(t, {})
            if backoff and now < _backoff_until(st):
                skipped.append({"target": t, "host": st.get("host"), "storage": None,
                                "perf_days": [], "history": None, "errors": [],
                                "status": "skipped",
                                "stopped": f"backed off after {st.get('fails')} failed runs; "
                                           f"last error: {st.get('last_error')}", "secs": 0})
            else:
                todo.append(t)
        with ThreadPoolExecutor(max_workers=max(1, min(parallel, 64))) as pool:
            done = list(pool.map(
                lambda t: collect_host(cfg, t, evidence, quick, perf_days, storage, keep_days),
                todo))
        # update per-target state (re-read: a manual refresh may have run meanwhile)
        state = load_state(evidence)
        for r in done:
            st = state.setdefault(r["target"], {})
            st["host"] = r["host"] or st.get("host")
            st["last_attempt"] = _iso()
            st["last_attempt_epoch"] = time.time()
            st["last_status"] = r["status"]
            if r["status"] == "failed":
                st["fails"] = int(st.get("fails", 0)) + 1
                st["last_error"] = (r["stopped"] or "; ".join(r["errors"]))[:300]
            else:
                st["fails"] = 0
                st["last_ok"] = _iso()
                st["last_error"] = "; ".join(r["errors"])[:300] or None
        state_path(evidence).parent.mkdir(parents=True, exist_ok=True)
        _write_atomic(state_path(evidence), json.dumps(state, indent=1).encode())
        by_target = {r["target"]: r for r in done + skipped}
        return [by_target[t] for t in targets]

    if multi:
        with _Lock(evidence, run_id):
            results = body()
    else:
        results = body()

    finished = _now()
    counts = {k: sum(1 for r in results if r["status"] == k)
              for k in ("ok", "partial", "failed", "skipped")}
    run = {"event": "collect_run", "run_id": run_id, "by": who(), "pid": os.getpid(),
           "started": _iso(started), "finished": _iso(finished),
           "secs": round((finished - started).total_seconds(), 1),
           "targets": len(targets), "parallel": parallel, "quick": quick,
           "perf_days": perf_days, "storage": storage, "backoff": backoff,
           "keep_days": keep_days, "counts": counts}
    keys = ("target", "host", "status", "storage", "perf_days", "history", "errors", "stopped",
            "secs")
    rows = [run] + [{"event": "collect_host", "run_id": run_id, "ts": _iso(finished),
                     **{k: r.get(k) for k in keys}} for r in results]
    _append_jsonl(evidence / "_logs" / "collect.jsonl", rows)
    _write_atomic(evidence / "last_collect.json",
                  json.dumps({**run, "ts": run["finished"], "ok": counts["ok"],
                              "results": results}, indent=2).encode())
    if status:
        from .status import write_status
        write_status(evidence)
    return results
