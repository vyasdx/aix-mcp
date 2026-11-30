"""Two separate views of every host: collection status and host health.

Collection status: did we get good data from the host? (owner: automation / tooling)
  RED    the last collection failed (unreachable, timed out, refused), the host is backed
         off, there is no storage evidence, or the evidence is older than the stale limit
  AMBER  collected, but partially (some requests failed) or some checks did not answer
  GREEN  collected fully and the evidence is fresh

Host health: what does the data say about the host? (owner: AIX operations)
  UNKNOWN  no storage evidence, or it is older than the stale limit: nothing can be said
  RED      a finding at the red severity (default high, e.g. a disk with no working path)
  AMBER    medium findings
  GREEN    nothing at medium or above
Health is judged from the newest good evidence; when the latest collection failed but the
evidence is still within the limit, the reasons say what time the picture is from.

Inputs are only files in the evidence directory: the .kh files, the newest performance day
per host, and <evidence>/_state/collect_state.json written by `aix-mcp collect`.
`write_status` stores both views in <evidence>/_status/ and appends a summary to
<evidence>/_logs/status.jsonl, so the history is kept.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .findings import SEVERITY_ORDER, all_findings
from .perf import parse_nmon_file, perf_findings, summarise
from .records import Collection, load_dir

COLLECTION_STATES = ("red", "amber", "green")
HEALTH_STATES = ("red", "amber", "unknown", "green")
DEFAULT_STALE_HOURS = 24.0


def _age_hours(collected_at: str | None, now: datetime) -> float | None:
    try:
        t = datetime.strptime(collected_at or "", "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return round((now - t).total_seconds() / 3600, 1)


def _list(fs: list[dict[str, Any]], n: int = 3) -> str:
    out = ", ".join(f"{f['id']} {f['subject']}" for f in fs[:n])
    return out + (f" and {len(fs) - n} more" if len(fs) > n else "")


def host_status(host: str, col: Collection | None, perf_day: dict[str, Any] | None,
                st: dict[str, Any] | None, now: datetime,
                stale_hours: float = DEFAULT_STALE_HOURS,
                red_severity: str = "high") -> dict[str, Any]:
    st = st or {}
    last = st.get("last_status")
    age = _age_hours(col.collected_at, now) if col else None
    stale = bool(stale_hours) and age is not None and age > stale_hours

    # ---------------- collection status
    c_red: list[str] = []
    c_amber: list[str] = []
    if last == "failed":
        msg = f"collection failed: {st.get('last_error') or 'no detail'}"
        if int(st.get("fails", 0)) > 1:
            msg += f" ({st['fails']} runs in a row; retries are backed off)"
        c_red.append(msg)
    elif last == "partial":
        c_amber.append(f"collection partial: {st.get('last_error') or 'some requests failed'}")
    if col is None:
        c_red.append("no storage evidence")
    elif stale:
        c_red.append(f"evidence is {age} h old (limit {stale_hours:g} h)")

    findings: list[dict[str, Any]] = all_findings(col) if col else []
    missing = [f for f in findings if f["id"] == "check_missing"]
    if missing:
        c_amber.append(f"{len(missing)} check(s) did not answer: {_list(missing)}")
    collection = {
        "status": "red" if c_red else "amber" if c_amber else "green",
        "reasons": c_red + c_amber,
        "last_attempt": st.get("last_attempt"),
        "last_collection": last,
    }

    # ---------------- host health (findings only; gaps belong to collection)
    findings = [f for f in findings if f["id"] != "check_missing"]
    if perf_day:
        findings += perf_findings(perf_day)
    by_sev = {s: [f for f in findings if f["severity"] == s] for s in SEVERITY_ORDER}
    h_red: list[str] = []
    h_amber: list[str] = []
    floor = SEVERITY_ORDER.get(red_severity, 99)
    for sev in ("high", "medium"):
        fs = by_sev[sev]
        if fs:
            line = f"{len(fs)} {sev}: {_list(fs)}"
            (h_red if SEVERITY_ORDER[sev] >= floor else h_amber).append(line)
    if col is None:
        h_status, h_reasons = "unknown", ["no storage evidence: health cannot be judged"]
    elif stale:
        h_status = "unknown"
        h_reasons = [f"evidence is {age} h old: health cannot be judged"] + [
            f"(last known) {r}" for r in h_red + h_amber]
    else:
        h_status = "red" if h_red else "amber" if h_amber else "green"
        h_reasons = h_red + h_amber
        if last == "failed":
            h_reasons.append(f"judged from evidence {age} h old; the latest collection failed")
    health = {
        "status": h_status, "reasons": h_reasons,
        "high": len(by_sev["high"]), "medium": len(by_sev["medium"]), "low": len(by_sev["low"]),
    }
    return {"host": host, "collected_at": col.collected_at if col else None,
            "evidence_age_hours": age, "collection": collection, "health": health}


def compute(hosts: dict[str, Collection], perf_latest: dict[str, dict[str, Any]],
            state: dict[str, dict[str, Any]], stale_hours: float = DEFAULT_STALE_HOURS,
            red_severity: str = "high", now: datetime | None = None) -> list[dict[str, Any]]:
    """Both views for every host known from evidence or from the collection state."""
    now = now or datetime.now(timezone.utc)
    st_by_host: dict[str, dict[str, Any]] = {}
    for target, st in state.items():
        name = st.get("host") or target
        old = st_by_host.get(name)
        if old is None or (st.get("last_attempt") or "") > (old.get("last_attempt") or ""):
            st_by_host[name] = st
    names = sorted(set(hosts) | set(st_by_host))
    return [host_status(h, hosts.get(h), perf_latest.get(h), st_by_host.get(h), now,
                        stale_hours, red_severity) for h in names]


def view(rows: list[dict[str, Any]], which: str) -> list[dict[str, Any]]:
    """Rows of one view ('collection' or 'health'), worst first."""
    order = {s: i for i, s in enumerate(COLLECTION_STATES if which == "collection"
                                        else HEALTH_STATES)}
    return sorted(rows, key=lambda r: (order[r[which]["status"]], r["host"]))


def counts(rows: list[dict[str, Any]], which: str) -> dict[str, int]:
    states = COLLECTION_STATES if which == "collection" else HEALTH_STATES
    return {s: sum(1 for r in rows if r[which]["status"] == s) for s in states}


def latest_perf(evidence: Path) -> dict[str, dict[str, Any]]:
    """Summary of the newest performance day per host (one file per host is parsed)."""
    newest: dict[str, Path] = {}
    for p in list(evidence.rglob("*.nmon.csv")) + list(evidence.rglob("*.nmon")):
        if p.parent.name != "perf":
            continue
        host = p.parent.parent.name
        if host not in newest or p.name > newest[host].name:
            newest[host] = p
    out = {}
    for host, p in newest.items():
        day = parse_nmon_file(p)
        if day.date:
            s = summarise(day)
            s["host"] = host
            out[host] = s
    return out


def load_state(evidence: Path) -> dict[str, dict[str, Any]]:
    try:
        return json.loads((evidence / "_state" / "collect_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


TITLES = {"collection": "Collection status (did we get good data?)",
          "health": "Host health (what does the data say?)"}


def format_text(rows: list[dict[str, Any]], which: str, when: str | None = None) -> str:
    when = when or datetime.now(timezone.utc).isoformat(timespec="seconds")
    c = counts(rows, which)
    head = "   ".join(f"{s.upper()} {n}" for s, n in c.items())
    out = [f"{TITLES[which]} {when}: {len(rows)} hosts   {head}", ""]
    ordered = view(rows, which)
    for s in c:
        if s == "green":
            continue
        group = [r for r in ordered if r[which]["status"] == s]
        if not group:
            continue
        out.append(s.upper())
        for r in group:
            age = f"{r['evidence_age_hours']} h" if r["evidence_age_hours"] is not None else "-"
            reasons = r[which]["reasons"] or ["-"]
            out.append(f"  {r['host']:<20} evidence {age:>8}  {reasons[0]}")
            for extra in reasons[1:]:
                out.append(f"  {'':<20} {'':>17}  {extra}")
        out.append("")
    green = [r["host"] for r in ordered if r[which]["status"] == "green"]
    if green:
        out.append("GREEN")
        line = " "
        for h in green:
            if len(line) + len(h) > 90:
                out.append(line)
                line = " "
            line += " " + h
        out.append(line)
    return "\n".join(out).rstrip() + "\n"


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def build(evidence: Path, stale_hours: float = DEFAULT_STALE_HOURS,
          red_severity: str = "high") -> list[dict[str, Any]]:
    return compute(load_dir(evidence) if evidence.is_dir() else {}, latest_perf(evidence),
                   load_state(evidence), stale_hours, red_severity)


def write_status(evidence: Path, stale_hours: float = DEFAULT_STALE_HOURS,
                 red_severity: str = "high") -> list[dict[str, Any]]:
    """Store both views in <evidence>/_status and log a summary line."""
    rows = build(evidence, stale_hours, red_severity)
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write_atomic(evidence / "_status" / "status_latest.json", json.dumps({
        "ts": when, "collection": counts(rows, "collection"), "health": counts(rows, "health"),
        "hosts": rows}, indent=1))
    for which in ("collection", "health"):
        _write_atomic(evidence / "_status" / f"{which}_latest.txt",
                      format_text(rows, which, when))
    log = evidence / "_logs" / "status.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    line = {"ts": when, "event": "estate_status"}
    for which in ("collection", "health"):
        line[which] = counts(rows, which)
        line[f"{which}_red"] = [r["host"] for r in rows if r[which]["status"] == "red"]
    line["health_unknown"] = [r["host"] for r in rows if r["health"]["status"] == "unknown"]
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")
    return rows
