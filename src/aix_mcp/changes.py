"""What changed on a host: frame moves (LPM), partition id, AIX and VIOS level, system
firmware and device microcode, disks, filesystems and adapters, plus entitlement, virtual CPUs and memory from the daily
performance history.

The newest collection is compared with the older runs that ``aix-mcp collect --keep-days``
keeps in ``<host>/history``. The window is the ``since_hours`` before each host's newest
collection, and every change names the two collections it comes from. The differences are
computed here, in code, so the AI reports them instead of comparing files itself.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from typing import Any

from .records import Collection

CATEGORY_ORDER = {"frame": 0, "partition": 1, "os": 2, "firmware": 3, "disk": 4,
                  "filesystem": 5, "adapter": 6, "cpu": 7, "memory": 8}


def _ts(collected_at: str) -> datetime:
    return datetime.strptime(collected_at, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)


def _stamp(t: datetime) -> str:
    return t.strftime("%Y%m%dT%H%M%SZ")


def _frame(ident: dict[str, Any]) -> str | None:
    if not ident.get("machine_serial"):
        return None
    return f"{ident.get('machine_type_model') or '?'} {ident['machine_serial']}"


def _item(category: str, change: str, subject: str, before: Any, after: Any, seen_at: str,
          summary: str) -> dict[str, Any]:
    return {"category": category, "change": change, "subject": subject, "before": before,
            "after": after, "seen_at": seen_at, "summary": summary}


def identity_changes(runs: list[Collection]) -> list[dict[str, Any]]:
    """Walk consecutive runs, so a move and a move back inside the window both show."""
    out = []
    for a, b in pairwise(runs):
        ia, ib = a.identity(), b.identity()
        fa, fb = _frame(ia), _frame(ib)
        if fa and fb and fa != fb:
            out.append(_item("frame", "frame_move", "partition", fa, fb, b.collected_at,
                             f"Now on frame {fb}, was on {fa}: live partition mobility (LPM) "
                             f"or a restart on another frame between {a.collected_at} and "
                             f"{b.collected_at}"))
        pa, pb = ia.get("partition_id"), ib.get("partition_id")
        if pa is not None and pb is not None and pa != pb:
            out.append(_item("partition", "partition_id", "partition", pa, pb, b.collected_at,
                             f"HMC partition id changed from {pa} to {pb}"))
        for key, label in (("oslevel", "AIX level"), ("ioslevel", "VIOS level")):
            va, vb = ia.get(key), ib.get(key)
            if va and vb and va != vb:
                out.append(_item("os", key, key, va, vb, b.collected_at,
                                 f"{label} changed from {va} to {vb}"))
        wa, wb = ia.get("firmware"), ib.get("firmware")
        if wa and wb and wa != wb:
            why = (" with the frame move (the new frame runs its own firmware)"
                   if fa and fb and fa != fb else ": a firmware update on this frame")
            out.append(_item("firmware", "firmware", "system firmware", wa, wb, b.collected_at,
                             f"System firmware changed from {wa} to {wb}{why}"))
    return out


def _diff(kind: str, old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]],
          seen_at: str, label: Callable[[dict[str, Any]], str]) -> list[dict[str, Any]]:
    out = []
    for k in sorted(new.keys() - old.keys()):
        out.append(_item(kind, f"{kind}_added", label(new[k]), None, new[k].get("size_mb"),
                         seen_at, f"{label(new[k])} added"
                         + (f" ({new[k]['size_mb']} MB)" if new[k].get("size_mb") else "")))
    for k in sorted(old.keys() - new.keys()):
        vg = old[k].get("vg") if kind == "disk" else None
        out.append(_item(kind, f"{kind}_removed", label(old[k]), old[k].get("size_mb"), None,
                         seen_at, f"{label(old[k])} no longer present"
                         + (f" (was in volume group {vg})" if vg else "")))
    for k in sorted(old.keys() & new.keys()):
        a, b = old[k].get("size_mb"), new[k].get("size_mb")
        if a is not None and b is not None and a != b:
            out.append(_item(kind, f"{kind}_resized", label(new[k]), a, b, seen_at,
                             f"{label(new[k])} {'grew' if b > a else 'shrank'} from {a} MB to "
                             f"{b} MB"))
        if kind == "disk" and old[k].get("vg") != new[k].get("vg"):
            out.append(_item("disk", "disk_vg", label(new[k]), old[k].get("vg"),
                             new[k].get("vg"), seen_at,
                             f"{label(new[k])} volume group changed from "
                             f"{old[k].get('vg') or 'none'} to {new[k].get('vg') or 'none'}"))
    return out


def microcode_changes(base: Collection, cur: Collection) -> list[dict[str, Any]]:
    """Device microcode (lsmcode -A) by device name. Devices that appear or go are already
    reported as adapters or disks added or removed."""
    old = {u["device"]: u.get("microcode") for u in base.get("U")}
    new = {u["device"]: u.get("microcode") for u in cur.get("U")}
    return [_item("firmware", "microcode", d, old[d], new[d], cur.collected_at,
                  f"{d} microcode changed from {old[d]} to {new[d]}")
            for d in sorted(old.keys() & new.keys())
            if old[d] and new[d] and old[d] != new[d]]


def capacity_changes(base: Collection, cur: Collection) -> list[dict[str, Any]]:
    """Disks (matched by PVID when both runs have it, else by name, so a renumbered hdisk
    is not reported as removed and added), filesystems and adapters."""
    common = ({d["pvid"] for d in base.get("D") if d.get("pvid")}
              & {d["pvid"] for d in cur.get("D") if d.get("pvid")})

    def disks(c: Collection) -> dict[str, dict[str, Any]]:
        return {(d["pvid"] if d.get("pvid") in common else f"name:{d['disk']}"): d
                for d in c.get("D")}

    seen = cur.collected_at
    out = _diff("disk", disks(base), disks(cur), seen, lambda d: f"disk {d['disk']}")
    out += _diff("filesystem", {f["mountpoint"]: f for f in base.get("F")},
                 {f["mountpoint"]: f for f in cur.get("F")}, seen,
                 lambda f: f"filesystem {f['mountpoint']}")
    # adapters by name: location codes (and NPIV WWPNs) change with a frame move
    out += _diff("adapter", {a["adapter"]: a for a in base.get("A")},
                 {a["adapter"]: a for a in cur.get("A")}, seen,
                 lambda a: f"adapter {a['adapter']}")
    return out


def perf_changes(days: list[dict[str, Any]], start: datetime) -> list[dict[str, Any]]:
    """Entitlement, virtual CPUs and memory per day (daily maximum), day over day."""
    first = (start - timedelta(days=1)).strftime("%Y-%m-%d")
    days = [d for d in days if d.get("date", "") >= first]
    out = []
    for a, b in pairwise(days):
        for key, cat, label, unit in (("entitled", "cpu", "Entitled capacity", ""),
                                      ("virtual_cpus", "cpu", "Virtual CPUs", ""),
                                      ("memory_mb", "memory", "Memory", " MB")):
            va, vb = a.get(key), b.get(key)
            if va is not None and vb is not None and va != vb:
                out.append(_item(cat, key, key, va, vb, b["date"],
                                 f"{label} changed from {va}{unit} to {vb}{unit} "
                                 f"(daily maximum, {a['date']} to {b['date']})"))
    return out


def host_changes(cur: Collection, history: list[tuple[str, Path]],
                 perf_days: list[dict[str, Any]], since_hours: float,
                 header: Callable[[Path], Collection],
                 full: Callable[[Path], Collection]) -> dict[str, Any]:
    """Changes in the ``since_hours`` before ``cur``. ``baseline_at`` is None when there is
    no older run at all: the host is then unknown, never "unchanged"."""
    end = _ts(cur.collected_at)
    start = end - timedelta(hours=since_hours)
    older = [(ts, p) for ts, p in history if ts < cur.collected_at]
    before = [(ts, p) for ts, p in older if _ts(ts) <= start]
    inside = [(ts, p) for ts, p in older if _ts(ts) > start]
    res: dict[str, Any] = {"host": cur.host, "collected_at": cur.collected_at,
                           "window_start": _stamp(start), "baseline_at": None,
                           "partial_window": False, "changes": []}
    if before:
        base_ts, base_path = before[-1]
    elif inside:
        (base_ts, base_path), inside = inside[0], inside[1:]
        res["partial_window"] = True  # history starts after the window start
    else:
        res["changes"] = perf_changes(perf_days, start)
        return res
    res["baseline_at"] = base_ts
    base = full(base_path)
    runs = [base] + [header(p) for _, p in inside] + [cur]
    res["changes"] = (identity_changes(runs) + microcode_changes(base, cur)
                      + capacity_changes(base, cur)
                      + perf_changes(perf_days, start))
    res["changes"].sort(key=lambda c: (CATEGORY_ORDER[c["category"]], c["seen_at"], c["subject"]))
    return res
