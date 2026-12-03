"""Daily inventory: one row per host with its configuration items, and what changed.

Each row holds the current value of every item (frame, partition, AIX/VIOS level,
firmware, the VIOS that serve it, entitlement, virtual CPUs, memory, paging space use,
disks) and, for the configuration items that differ from the baseline, the old value.
The baseline is the newest older run at or before ``since_hours`` before the host's
newest collection (as in aix_changes); CPU and memory come from the daily performance
history. Rows are computed here, in code, so a CSV for 1000 hosts never depends on an
AI copying numbers.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .changes import _ts
from .records import Collection

# configuration items compared with the baseline, in CSV order
CONFIG_FIELDS = ("machine_type_model", "machine_serial", "frame_name", "partition_id",
                 "partition_name", "oslevel", "ioslevel", "firmware", "vios",
                 "entitled", "virtual_cpus", "memory_mb", "disks", "disk_gb")
CSV_FIELDS = ("host", "role", "frame_name", "machine_type_model", "machine_serial",
              "partition_id", "partition_name", "vios", "vios_clients", "oslevel", "ioslevel",
              "firmware", "entitled", "virtual_cpus", "memory_mb", "paging_used_pct_max",
              "disks", "disk_gb", "filesystems", "collected_at", "baseline_at", "perf_date",
              "changed", "changes")


def frame_names(directory: Path) -> dict[str, str]:
    """Optional ``frame_names.csv`` in the evidence directory: ``serial,name`` per line.
    AIX knows a frame's serial, not the name the HMC gives it."""
    p = Path(directory) / "frame_names.csv"
    if not p.is_file():
        return {}
    out = {}
    for row in csv.reader(p.read_text(encoding="utf-8").splitlines()):
        if len(row) >= 2 and row[0].strip() and not row[0].startswith("#"):
            out[row[0].strip()] = row[1].strip()
    return out


def _served_by(hosts: dict[str, Collection]) -> tuple[dict[tuple[str, int], set[str]],
                                                     dict[str, set[int]]]:
    """(frame serial, partition id) -> VIOS that map an adapter to it, and VIOS -> client ids."""
    by_client: dict[tuple[str, int], set[str]] = {}
    clients: dict[str, set[int]] = {}
    for c in hosts.values():
        if c.role != "VIOS":
            continue
        serial = c.identity().get("machine_serial")
        for r in c.get("N") + c.get("V"):
            cid = str(r.get("client_id") or "").strip()
            if not serial or not cid.isdigit() or int(cid) == 0:
                continue
            by_client.setdefault((serial, int(cid)), set()).add(c.host)
            clients.setdefault(c.host, set()).add(int(cid))
    return by_client, clients


def _config(col: Collection, names: dict[str, str]) -> dict[str, Any]:
    ident = col.identity()
    sizes = [d["size_mb"] for d in col.get("D") if isinstance(d.get("size_mb"), int)]
    return {
        "host": col.host, "role": col.role,
        "machine_type_model": ident.get("machine_type_model"),
        "machine_serial": ident.get("machine_serial"),
        "frame_name": names.get(ident.get("machine_serial") or ""),
        "partition_id": ident.get("partition_id"),
        "partition_name": ident.get("partition_name"),
        "oslevel": ident.get("oslevel"), "ioslevel": ident.get("ioslevel"),
        "firmware": ident.get("firmware"),
        "disks": len(col.get("D")) or None,
        "disk_gb": round(sum(sizes) / 1024, 1) if sizes else None,
        "filesystems": len(col.get("F")) or None,
        "collected_at": col.collected_at,
    }


def _perf_pick(days: list[dict[str, Any]], since_hours: float
               ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Newest perf day, and the newest day at least since_hours (rounded up to days) older."""
    if not days:
        return None, None
    cur = days[-1]
    back = max(1, -(-int(since_hours) // 24))
    try:
        limit = (date.fromisoformat(cur["date"]) - timedelta(days=back)).isoformat()
    except (KeyError, ValueError):
        return cur, None
    older = [d for d in days[:-1] if d.get("date", "") <= limit]
    return cur, (older[-1] if older else None)


def _perf_values(d: dict[str, Any] | None) -> dict[str, Any]:
    if not d:
        return {"entitled": None, "virtual_cpus": None, "memory_mb": None}
    vp = d.get("virtual_cpus")
    return {"entitled": d.get("entitled"),
            "virtual_cpus": int(vp) if isinstance(vp, float) and vp.is_integer() else vp,
            "memory_mb": d.get("memory_mb")}


def baseline_path(cur: Collection, history: list[tuple[str, Path]],
                  since_hours: float) -> tuple[str | None, Path | None]:
    """Newest older run at or before the window start; else the oldest run inside it."""
    start = _ts(cur.collected_at) - timedelta(hours=since_hours)
    older = [(ts, p) for ts, p in history if ts < cur.collected_at]
    before = [(ts, p) for ts, p in older if _ts(ts) <= start]
    if before:
        return before[-1]
    return older[0] if older else (None, None)


def build_inventory(hosts: dict[str, Collection],
                    history: Callable[[str], list[tuple[str, Path]]],
                    load: Callable[[Path], Collection],
                    perf: dict[str, list[dict[str, Any]]],
                    since_hours: float = 24,
                    names: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """One row per host, sorted by host. ``changes`` lists {field, before, after} for each
    configuration item that differs from the baseline; ``baseline_at`` None means there is
    nothing to compare with (changes unknown, never 'unchanged')."""
    names = names or {}
    by_client, clients = _served_by(hosts)
    base_cols: dict[str, Collection] = {}
    base_at: dict[str, str | None] = {}
    for h, col in hosts.items():
        ts, path = baseline_path(col, history(h), since_hours)
        base_at[h] = ts
        if path is not None:
            base_cols[h] = load(path)
    base_by_client, _ = _served_by(base_cols)
    # VIOS mappings are compared only when every VIOS has a baseline run too
    all_vios = {h for h, c in hosts.items() if c.role == "VIOS"}
    vios_comparable = bool(all_vios) and all_vios <= base_cols.keys()

    rows = []
    for h in sorted(hosts):
        col = hosts[h]
        row = _config(col, names)
        pcur, pold = _perf_pick(perf.get(h, []), since_hours)
        row.update(_perf_values(pcur))
        pg = ((pcur or {}).get("pgsp_used_pct") or {}).get("max")
        row["paging_used_pct_max"] = pg
        row["perf_date"] = (pcur or {}).get("date")
        if col.role == "VIOS":
            row["vios"] = None
            row["vios_clients"] = len(clients.get(h, ())) or None
        else:
            key = (row["machine_serial"], row["partition_id"])
            row["vios"] = ", ".join(sorted(by_client.get(key, ()))) or None
            row["vios_clients"] = None
        row["baseline_at"] = base_at[h]

        changes = []
        if h in base_cols:
            old = _config(base_cols[h], names)
            if col.role != "VIOS":
                okey = (old["machine_serial"], old["partition_id"])
                if vios_comparable:
                    old["vios"] = ", ".join(sorted(base_by_client.get(okey, ()))) or None
                else:
                    old["vios"] = row["vios"]
            else:
                old["vios"] = None
            old.update(_perf_values(pold) if pold else
                       {k: row[k] for k in ("entitled", "virtual_cpus", "memory_mb")})
            for f in CONFIG_FIELDS:
                a, b = old.get(f), row.get(f)
                if a is not None and b is not None and a != b:
                    changes.append({"field": f, "before": a, "after": b})
                elif a is not None and b is None and f in ("vios", "disks"):
                    # mapping or all disks gone; a None 'before' (e.g. the old frame's VIOS
                    # are not in the evidence) is unknown, not a change
                    changes.append({"field": f, "before": a, "after": b})
        elif pold is not None:
            # no older storage run, but the performance history can still show CPU/memory
            for f, a in _perf_values(pold).items():
                if a is not None and row[f] is not None and a != row[f]:
                    changes.append({"field": f, "before": a, "after": row[f]})
        row["changes"] = changes
        rows.append(row)
    return rows


def mapped_without_evidence(hosts: dict[str, Collection]) -> list[str]:
    """Client LPARs named in a VIOS mapping that have no evidence of their own."""
    have = {(c.identity().get("machine_serial"), c.identity().get("partition_id"))
            for c in hosts.values()}
    out = set()
    for c in hosts.values():
        if c.role != "VIOS":
            continue
        serial = c.identity().get("machine_serial")
        for r in c.get("N") + c.get("V"):
            cid = str(r.get("client_id") or "").strip()
            if cid.isdigit() and int(cid) and (serial, int(cid)) not in have:
                out.add(r.get("client_name") or f"partition {cid} on {serial}")
    return sorted(out)


def _fmt(v: Any) -> str:
    return "" if v is None else str(v)


def to_csv(rows: list[dict[str, Any]]) -> str:
    """Current value in each column; ``changed`` yes/no/unknown and ``changes`` as
    'field: before -> after; ...' for dashboards and spreadsheets."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(CSV_FIELDS)
    for r in rows:
        changed = ("unknown" if r["baseline_at"] is None and not r["changes"]
                   else "yes" if r["changes"] else "no")
        out = dict(r, changed=changed,
                   changes="; ".join(f"{c['field']}: {_fmt(c['before']) or '(none)'} -> {_fmt(c['after']) or '(none)'}"
                                     for c in r["changes"]))
        w.writerow([_fmt(out.get(k)) for k in CSV_FIELDS])
    return buf.getvalue()
