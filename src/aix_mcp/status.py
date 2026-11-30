"""Estate status: one GREEN / AMBER / RED line per host.

GREEN  the last collection worked, the evidence is fresh, and there is nothing at
       medium severity or above.
AMBER  the collection worked, but something needs a look: medium findings, a partial
       collection (some requests failed), or checks that did not answer.
RED    the host could not be collected (unreachable, timed out, refused), there is no
       storage evidence, the evidence is older than the stale limit, or there is a
       finding at the red severity (default: high, for example a disk with no
       working path).

Inputs are only files in the evidence directory: the .kh files, the newest performance
day per host, and <evidence>/_state/collect_state.json written by `aix-mcp collect`.
`write_status` stores the result in <evidence>/_status/ and appends a summary to
<evidence>/_logs/status.jsonl, so the history of the estate colour is kept.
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

ORDER = {"red": 0, "amber": 1, "green": 2}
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
    red: list[str] = []
    amber: list[str] = []
    st = st or {}
    last = st.get("last_status")

    if last == "failed":
        msg = f"collection failed: {st.get('last_error') or 'no detail'}"
        if int(st.get("fails", 0)) > 1:
            msg += f" ({st['fails']} runs in a row)"
        red.append(msg)
    elif last == "partial":
        amber.append(f"collection partial: {st.get('last_error') or 'some requests failed'}")

    findings: list[dict[str, Any]] = []
    age = None
    if col is None:
        red.append("no storage evidence")
    else:
        age = _age_hours(col.collected_at, now)
        if stale_hours and age is not None and age > stale_hours:
            red.append(f"evidence is {age} h old (limit {stale_hours:g} h)")
        findings = all_findings(col)
    if perf_day:
        findings += perf_findings(perf_day)

    missing = [f for f in findings if f["id"] == "check_missing"]
    if missing:
        amber.append(f"{len(missing)} check(s) did not answer: {_list(missing)}")
    floor = SEVERITY_ORDER.get(red_severity, 99)
    by_sev = {s: [f for f in findings if f["severity"] == s] for s in SEVERITY_ORDER}
    for sev in ("high", "medium"):
        fs = by_sev[sev]
        if not fs:
            continue
        line = f"{len(fs)} {sev}: {_list(fs)}"
        (red if SEVERITY_ORDER[sev] >= floor else amber).append(line)

    status = "red" if red else "amber" if amber else "green"
    return {
        "host": host, "status": status, "reasons": red + amber,
        "collected_at": col.collected_at if col else None,
        "evidence_age_hours": age,
        "last_attempt": st.get("last_attempt"),
        "last_collection": last,
        "high": len(by_sev["high"]), "medium": len(by_sev["medium"]), "low": len(by_sev["low"]),
    }


def compute(hosts: dict[str, Collection], perf_latest: dict[str, dict[str, Any]],
            state: dict[str, dict[str, Any]], stale_hours: float = DEFAULT_STALE_HOURS,
            red_severity: str = "high", now: datetime | None = None) -> list[dict[str, Any]]:
    """Status for every host known from evidence or from the collection state."""
    now = now or datetime.now(timezone.utc)
    st_by_host: dict[str, dict[str, Any]] = {}
    for target, st in state.items():
        name = st.get("host") or target
        old = st_by_host.get(name)
        if old is None or (st.get("last_attempt") or "") > (old.get("last_attempt") or ""):
            st_by_host[name] = st
    names = sorted(set(hosts) | set(st_by_host))
    rows = [host_status(h, hosts.get(h), perf_latest.get(h), st_by_host.get(h), now,
                        stale_hours, red_severity) for h in names]
    rows.sort(key=lambda r: (ORDER[r["status"]], r["host"]))
    return rows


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


def summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {s: sum(1 for r in rows if r["status"] == s) for s in ("green", "amber", "red")}


def format_text(rows: list[dict[str, Any]], when: str | None = None) -> str:
    c = summary(rows)
    when = when or datetime.now(timezone.utc).isoformat(timespec="seconds")
    out = [f"AIX estate status {when}: {len(rows)} hosts   "
           f"RED {c['red']}   AMBER {c['amber']}   GREEN {c['green']}", ""]
    for s in ("red", "amber"):
        group = [r for r in rows if r["status"] == s]
        if not group:
            continue
        out.append(s.upper())
        for r in group:
            age = f"{r['evidence_age_hours']} h" if r["evidence_age_hours"] is not None else "-"
            out.append(f"  {r['host']:<20} evidence {age:>8}  {r['reasons'][0]}")
            for extra in r["reasons"][1:]:
                out.append(f"  {'':<20} {'':>17}  {extra}")
        out.append("")
    green = [r["host"] for r in rows if r["status"] == "green"]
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
    """Store the status in <evidence>/_status and log a summary line."""
    rows = build(evidence, stale_hours, red_severity)
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write_atomic(evidence / "_status" / "status_latest.json",
                  json.dumps({"ts": when, "summary": summary(rows), "hosts": rows}, indent=1))
    _write_atomic(evidence / "_status" / "status_latest.txt", format_text(rows, when))
    log = evidence / "_logs" / "status.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "ts": when, "event": "estate_status", **summary(rows),
            "red_hosts": [r["host"] for r in rows if r["status"] == "red"],
            "amber_hosts": [r["host"] for r in rows if r["status"] == "amber"],
        }) + "\n")
    return rows
