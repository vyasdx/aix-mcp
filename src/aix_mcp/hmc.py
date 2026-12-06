"""HMC evidence (EXPERIMENTAL, branch hmc-synthetic): read-only HMC data for estates that IBM
Power Autonomous Operations (PAO) cannot serve (HMC below 11.2.1120.0, or no PAO).

One HMC collection is one ``<hmc>_hmc_<UTC>.hk`` file (``.hk``, so the AIX tools never read it
as a host). Each line is ``TYPE|field|...`` like the AIX ``.kh`` records. The layout follows the
list-only HMC commands in the design (doc 13 section 16); it is **[ASSUMED] until tested on a real
HMC**: the demo estate writes synthetic files in this layout.

  H|key|value                                   hmc, collected_at, hmc_version, collector, version
  C|check|status|secs|rc|reason|command         one per HMC command (OK, ERROR, MISSING, NA)
  S|frame|type_model|serial|state|fw_installed|fw_activated|fw_accepted
        lssyscfg -r sys -F name,type_model,serial_num,state  +  lslic -m <sys> -t sys
  R|frame|lpar|lpar_id|env|state|os_version|curr_profile|proc_mode|entitled|vcpus|mem_mb
        lssyscfg -r lpar -m <sys>  +  lshwres -r proc|mem -m <sys> --level lpar
  W|problem_num|frame|refcode|status|created|last_reported|text|fru|lpar
        lssvcevents -t hardware -d 7  (open and closed; tools filter on status)
  Z|frame|lpar|refcode|time                     lsrefcode -r sys|lpar -m <sys>  (current SRCs)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .records import _value, iter_files

LAYOUT: dict[str, tuple[str, ...]] = {
    "H": ("key", "value"),
    "C": ("check", "status", "secs", "rc", "reason", "command"),
    "S": ("frame", "type_model", "serial", "state", "fw_installed", "fw_activated", "fw_accepted"),
    "R": ("frame", "lpar", "lpar_id", "env", "state", "os_version", "curr_profile", "proc_mode",
          "entitled", "vcpus", "mem_mb"),
    "W": ("problem_num", "frame", "refcode", "status", "created", "last_reported", "text", "fru",
          "lpar"),
    "Z": ("frame", "lpar", "refcode", "time"),
}
INT = {"lpar_id", "vcpus", "mem_mb", "rc"}
FLOAT = {"entitled", "secs"}
FRAME_OK = {"Operating", "Standby"}


def _val(name: str, raw: str) -> Any:
    v = _value(name, raw)
    if v is None or not isinstance(v, str):
        return v
    if name in INT and re.fullmatch(r"-?\d+", v):
        return int(v)
    if name in FLOAT and re.fullmatch(r"-?\d+(\.\d+)?", v):
        return float(v)
    return v


@dataclass
class HmcCollection:
    source: str
    header: dict[str, str] = field(default_factory=dict)
    records: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    @property
    def hmc(self) -> str:
        return self.header.get("hmc") or "unknown"

    @property
    def collected_at(self) -> str:
        return self.header.get("collected_at") or ""

    def get(self, rtype: str) -> list[dict[str, Any]]:
        return self.records.get(rtype, [])


def parse_hmc_text(text: str, source: str = "<text>") -> HmcCollection:
    col = HmcCollection(source=source)
    for line in text.splitlines():
        line = line.rstrip("\r\n")
        if "|" not in line:
            continue
        rtype, _, rest = line.partition("|")
        names = LAYOUT.get(rtype)
        if names is None:
            continue
        parts = rest.split("|")
        parts = parts[: len(names) - 1] + ["|".join(parts[len(names) - 1:])]
        parts += [""] * (len(names) - len(parts))
        rec = {n: _val(n, p) for n, p in zip(names, parts)}
        if rtype == "H":
            col.header[rec["key"]] = rest.partition("|")[2]
        else:
            col.records.setdefault(rtype, []).append(rec)
    return col


def load_hmc_dir(directory: str | Path) -> dict[str, HmcCollection]:
    """Newest ``.hk`` run per HMC (``history/`` folders are skipped)."""
    latest: dict[str, HmcCollection] = {}
    for p in iter_files(directory, (".hk",)):
        col = parse_hmc_text(p.read_text(encoding="utf-8", errors="replace"), source=p.name)
        old = latest.get(col.hmc)
        if old is None or col.collected_at > old.collected_at:
            latest[col.hmc] = col
    return latest


def _fw_num(level: str | None) -> tuple[int, ...]:
    """'FW1060.60 (ML1060_112)' -> (1060, 60) for ordering; () if unknown."""
    m = re.search(r"FW(\d+)\.(\d+)", level or "")
    return (int(m[1]), int(m[2])) if m else ()


def hmc_findings(col: HmcCollection) -> list[dict[str, Any]]:
    out = []

    def add(fid, sev, frame, subject, summary, ev):
        out.append({"hmc": col.hmc, "frame": frame, "id": fid, "severity": sev, "subject": subject,
                    "summary": summary, "evidence": ev, "collected_at": col.collected_at})

    frames = col.get("S")
    newest = max((_fw_num(f["fw_activated"]) for f in frames), default=())
    for f in frames:
        if f["state"] not in FRAME_OK:
            add("hmc_frame_state", "high", f["frame"], f["frame"], f"frame state {f['state']}", dict(f))
        if f["fw_activated"] and f["fw_accepted"] and f["fw_activated"] != f["fw_accepted"]:
            add("hmc_firmware_not_accepted", "low", f["frame"], "system firmware",
                f"activated {f['fw_activated']} is not accepted (accepted side {f['fw_accepted']})",
                dict(f))
        if newest and _fw_num(f["fw_activated"]) and _fw_num(f["fw_activated"]) < newest:
            add("hmc_firmware_behind", "info", f["frame"], "system firmware",
                f"runs {f['fw_activated']}, older than the newest level in this estate", dict(f))
    for w in col.get("W"):
        if str(w["status"]).lower() == "open":
            add("hmc_open_serviceable_event", "medium", w["frame"], w["refcode"],
                f"open event {w['problem_num']} {w['refcode']}: {w['text']}", dict(w))
    for r in col.get("R"):
        if r["state"] not in ("Running", "Not Activated"):
            add("hmc_lpar_state", "medium", r["frame"], r["lpar"], f"LPAR state {r['state']}", dict(r))
    return out


def aix_join(frames: list[dict[str, Any]], identities: list[dict[str, Any]]) -> dict[tuple[str, int], str]:
    """(frame, lpar_id) -> AIX host, matched on serial + partition id. AIX reports the serial with a
    plant prefix (IBM,02 + 7 characters, e.g. 02SYN0001); the HMC shows the 7 characters."""
    by_serial = {f["serial"]: f["frame"] for f in frames if f.get("serial")}
    out = {}
    for i in identities:
        s, pid = i.get("machine_serial") or "", i.get("partition_id")
        for serial, frame in by_serial.items():
            if pid is not None and s.endswith(serial):
                out[(frame, pid)] = i["host"]
    return out
