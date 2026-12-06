"""MCP server for the AIX guest OS (evidence mode).

v0.1 reads collector output (``*.kh`` files) from an evidence directory on the
management tier. It never connects to AIX itself and has no tool that runs a
command. Collection over SSH with a forced-command dispatcher is on the roadmap
(docs/roadmap.md).

Design rules (see docs/design.md):
* every tool is read-only and has a typed outputSchema (models.py);
* estate-wide questions are answered by filtering here, with limit + cursor;
* every call writes one audit line, carrying the caller's W3C traceparent from
  ``_meta`` when present, so the calls of one agent script can be tied together.
"""

from __future__ import annotations

import base64
import getpass
import hashlib
import json
import logging
import os
import re
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations

from . import __version__
from .changes import host_changes
from .findings import SEVERITY_ORDER, all_findings, network_findings
from .hmc import aix_join, hmc_findings, load_hmc_dir
from .inventory import build_inventory, frame_names, mapped_without_evidence
from .models import (
    Change,
    ChangeCategory,
    ChangesPage,
    CollectionPage,
    CollectionStatus,
    DiskPaths,
    EthernetAdapter,
    Finding,
    FindingsPage,
    HealthPage,
    HmcEvent,
    HmcEventsPage,
    HmcFinding,
    HmcFrame,
    HmcFramesPage,
    HmcLpar,
    HmcLparsPage,
    HostHealth,
    HostInfo,
    HostNetwork,
    HostsPage,
    HostStorage,
    InventoryPage,
    InventoryRow,
    LparIdentity,
    MissingCheck,
    MissingPage,
    NetInterface,
    PathsPage,
    PerfDaySummary,
    PerfFinding,
    PerfFindingsPage,
    PerfPage,
    PerfRank,
    PerfRankMetric,
    PerfRankPage,
    Section,
    Severity,
)
from .perf import parse_nmon_file, perf_findings, summarise
from .records import (
    Collection,
    history_index,
    iter_files,
    load_dir,
    parse_file,
    read_header,
    to_dict,
)
from .status import DEFAULT_STALE_HOURS, load_state
from .status import compute as status_compute
from .status import counts as status_counts
from .status import view as status_view

INSTRUCTIONS = """\
Read-only view of AIX LPARs and VIOS partitions, built from collector evidence.
Start with aix_list_hosts. For estate-wide questions use aix_findings or
aix_path_health without a host: they filter here, so results stay small; follow
next_cursor for more. Every item carries evidence_age_hours: say how old the
evidence is. A check marked MISSING was not collected (slow, hung or stale
command); never treat missing data as healthy. Join with HMC-level tools on
machine_type_model + machine_serial + partition_id (aix_lpar_identity).
Performance history (aix_perf_*) comes from the AIX daily recording at 5-minute
intervals: aix_perf_top ranks the estate, aix_perf_summary covers one host.
Two separate status views, red first: aix_collection_status (did we get good data
from each host?) and aix_host_health (what does the data say?). A host whose
health is unknown has no fresh evidence: never call it healthy.
aix_changes lists what changed before each host's newest collection (frame moves,
AIX/VIOS level, disks, filesystems, adapters, entitlement, virtual CPUs, memory). A host
in hosts_without_history has nothing to compare with: its changes are unknown.
aix_inventory gives one row per host (frame, partition, levels, firmware, VIOS, CPU,
memory, paging, disks) with before/after for changed items: use it for the daily
inventory. For a CSV of the whole estate, `aix-mcp inventory --csv` writes it in code.
Network: aix_network gives one host's adapters (link, errors, drops, VLAN, SEA state) and
interfaces; throughput and received drops over time are in aix_perf_summary
(busiest_adapters) and aix_perf_top (net_kb_p95, net_drops_day).
"""

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_TRACEPARENT_RE = re.compile(r"^[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")

audit_log = logging.getLogger("aix_mcp.audit")


def _whoami() -> tuple[str, str]:
    """OS user running this server and the machine it runs on. AIX_MCP_USER overrides the
    user (for a wrapper that has already authenticated the person, e.g. a jump host)."""
    user = os.environ.get("AIX_MCP_USER")
    if not user:
        try:
            user = getpass.getuser()
        except Exception:
            user = "unknown"
    return re.sub(r"[^A-Za-z0-9._@-]", "_", user)[:64], socket.gethostname()


USER, MACHINE = _whoami()


def audit_path(template: str | None) -> Path | None:
    """AIX_MCP_AUDIT_LOG may contain {user} and {machine}, e.g. a central share
    /logs/aix-mcp/audit/{user}.jsonl, so each person writes their own file."""
    if not template:
        return None
    return Path(template.replace("{user}", USER).replace("{machine}", MACHINE))


def _setup_audit(path: str | None = None) -> None:
    if audit_log.handlers:
        return
    audit_log.setLevel(logging.INFO)
    audit_log.propagate = False
    # stdio servers must keep stdout for the protocol: audit goes to stderr and,
    # if a log path is given (or AIX_MCP_AUDIT_LOG is set), to that file as JSON lines.
    audit_log.addHandler(logging.StreamHandler(sys.stderr))
    p = audit_path(path or os.environ.get("AIX_MCP_AUDIT_LOG"))
    if p:
        p.parent.mkdir(parents=True, exist_ok=True)
        audit_log.addHandler(logging.FileHandler(p, encoding="utf-8"))


def _age_hours(collected_at: str) -> float | None:
    try:
        t = datetime.strptime(collected_at, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return round((datetime.now(timezone.utc) - t).total_seconds() / 3600, 1)


class Evidence:
    """Loads the evidence directory and reloads it when files change."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.stamp: tuple[int, float] | None = None
        self._hosts: dict[str, Collection] = {}
        self._perf: dict[str, list[dict[str, Any]]] = {}
        self._history: dict[str, list[tuple[str, Path]]] = {}
        self._cache: dict[tuple[str, Path], Collection] = {}
        self._hmcs: dict[str, Any] = {}

    def _files(self, *suffixes: str) -> list[Path]:
        # never walks history/ folders: older runs are read only by aix_changes
        return iter_files(self.directory, suffixes) if self.directory.is_dir() else []

    def _current_stamp(self) -> tuple[int, float]:
        # a collection always writes a new current file before it moves the old one to
        # history/, so this stamp also changes when the history does
        files = self._files(".kh", ".hk", ".nmon.csv", ".nmon")
        return len(files), max((f.stat().st_mtime for f in files), default=0.0)

    def _refresh(self) -> None:
        stamp = self._current_stamp()
        if stamp == self.stamp:
            return
        self._hosts = load_dir(self.directory) if self.directory.is_dir() else {}
        self._history = history_index(self.directory) if self.directory.is_dir() else {}
        self._hmcs = load_hmc_dir(self.directory) if self.directory.is_dir() else {}
        self._cache = {}
        perf: dict[str, dict[str, dict[str, Any]]] = {}
        for p in self._files(".nmon.csv", ".nmon"):
            day = parse_nmon_file(p)
            # files pulled by `aix-mcp collect` live in <evidence>/<host>/perf/
            host = p.parent.parent.name if p.parent.name == "perf" else (day.host or p.stem)
            if not day.date or not _HOST_RE.match(host):
                continue
            summ = summarise(day)
            summ["host"] = host
            old = perf.setdefault(host, {}).get(day.date)
            if old is None or summ["snapshots"] > old["snapshots"]:
                perf[host][day.date] = summ
        self._perf = {h: [d[k] for k in sorted(d)] for h, d in perf.items()}
        self.stamp = stamp

    def hosts(self) -> dict[str, Collection]:
        self._refresh()
        return self._hosts

    def perf_days(self, host: str | None, days: int) -> dict[str, list[dict[str, Any]]]:
        """Newest `days` daily summaries per host."""
        if not 1 <= days <= 92:
            raise ValueError("days must be between 1 and 92")
        self._refresh()
        if host:
            if not _HOST_RE.match(host):
                raise ValueError("host must be a short host name (letters, digits, . _ -)")
            if host not in self._perf:
                raise ValueError(f"no performance history for host {host!r}")
            return {host: self._perf[host][-days:]}
        return {h: v[-days:] for h, v in sorted(self._perf.items())}

    def hmcs(self) -> dict[str, Any]:
        self._refresh()
        return self._hmcs

    def history(self, host: str) -> list[tuple[str, Path]]:
        self._refresh()
        return self._history.get(host, [])

    def older_run(self, path: Path, whole: bool) -> Collection:
        """An older run from history/: the whole file for the baseline, only the header
        for the runs in between. History files never change, so they are cached."""
        key = ("full" if whole else "head", path)
        if key not in self._cache:
            self._cache[key] = parse_file(path) if whole else read_header(path)
        return self._cache[key]

    def host(self, name: str) -> Collection:
        if not _HOST_RE.match(name or ""):
            raise ValueError("host must be a short host name (letters, digits, . _ -)")
        col = self.hosts().get(name)
        if col is None:
            raise ValueError(f"no evidence for host {name!r}; call aix_list_hosts")
        return col

    def select(self, host: str | None) -> list[Collection]:
        if host:
            return [self.host(host)]
        return sorted(self.hosts().values(), key=lambda c: c.host)


def _query_key(tool: str, args: dict[str, Any], stamp: Any) -> str:
    raw = json.dumps([tool, args, stamp], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _page(items: list[Any], tool: str, args: dict[str, Any], stamp: Any,
          limit: int, cursor: str | None) -> tuple[list[Any], int, str | None]:
    """Slice items for one page. The cursor is bound to the tool, its other
    arguments and the evidence snapshot, so a stale or foreign cursor is refused."""
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    key = _query_key(tool, args, stamp)
    offset = 0
    if cursor:
        try:
            data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            offset, ckey = int(data["o"]), str(data["k"])
        except Exception:
            raise ValueError("cursor is not valid; start again without cursor") from None
        if ckey != key or offset < 0:
            raise ValueError("cursor does not match these arguments or the evidence changed; "
                             "start again without cursor")
    chunk = items[offset: offset + limit]
    nxt = None
    if offset + limit < len(items):
        nxt = base64.urlsafe_b64encode(
            json.dumps({"o": offset + limit, "k": key}).encode()).decode()
    return chunk, len(items), nxt


def _traceparent(ctx: Context | None) -> str | None:
    try:
        meta = ctx.request_context.meta if ctx else None
    except Exception:
        return None
    if meta is None:
        return None
    tp = getattr(meta, "traceparent", None) or (meta.model_extra or {}).get("traceparent")
    if tp is None:
        return None
    return tp if isinstance(tp, str) and _TRACEPARENT_RE.match(tp) else "invalid"


def _client(ctx: Context | None) -> str | None:
    """AI client name/version from the MCP handshake (e.g. 'claude-code 2.1')."""
    try:
        info = ctx.session.client_params.clientInfo  # type: ignore[union-attr]
        return f"{info.name} {info.version}"[:80]
    except Exception:
        return None


def _audit(ctx: Context | None, tool: str, args: dict[str, Any], t0: float,
           returned: int | None = None, error: str | None = None) -> None:
    audit_log.info(json.dumps({
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": "tool_call",
        "user": USER,
        "machine": MACHINE,
        "pid": os.getpid(),
        "client": _client(ctx),
        "tool": tool,
        "args": {k: v for k, v in args.items() if v is not None},
        "traceparent": _traceparent(ctx),
        "returned": returned,
        "error": error,
        "ms": round((time.monotonic() - t0) * 1000, 1),
    }, default=str))


def build_server(evidence_dir: str | Path, audit_log_path: str | None = None,
                 stale_hours: float | None = None) -> FastMCP:
    _setup_audit(audit_log_path)
    ev = Evidence(evidence_dir)
    if stale_hours is None:
        stale_hours = float(os.environ.get("AIX_MCP_STALE_HOURS", DEFAULT_STALE_HOURS))
    mcp = FastMCP("aix-mcp", instructions=INSTRUCTIONS)

    def run(ctx: Context | None, tool: str, args: dict[str, Any], fn):
        t0 = time.monotonic()
        try:
            out = fn()
        except Exception as e:
            _audit(ctx, tool, args, t0, error=str(e)[:200])
            raise
        _audit(ctx, tool, args, t0, returned=getattr(out, "returned", 1))
        return out

    def paged(model, items, tool, args, limit, cursor, hosts_considered, note=None, **extra):
        chunk, total, nxt = _page(items, tool, args, ev.stamp, limit, cursor)
        if nxt and note is None:
            note = f"{total} items; showing {len(chunk)}. Narrow with host or filters, or follow next_cursor."
        return model(total=total, returned=len(chunk), next_cursor=nxt,
                     hosts_considered=hosts_considered, note=note, items=chunk, **extra)

    @mcp.tool(annotations=READ_ONLY)
    def aix_list_hosts(ctx: Context, limit: int = DEFAULT_LIMIT,
                       cursor: str | None = None) -> HostsPage:
        """List hosts with evidence: role (LPAR/VIOS), AIX level, LPAR identity,
        evidence age and check counts."""
        args = {"limit": limit}

        def go():
            cols = ev.select(None)
            items = [HostInfo(**c.identity(), collected_at=c.collected_at,
                              evidence_age_hours=_age_hours(c.collected_at),
                              multipath=c.header.get("multipath"), checks=c.header.get("checks"))
                     for c in cols]
            return paged(HostsPage, items, "aix_list_hosts", args, limit, cursor, len(cols))
        return run(ctx, "aix_list_hosts", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_lpar_identity(ctx: Context, host: str) -> LparIdentity:
        """Partition id/name, machine type-model and serial for one host. Use it to join
        with HMC or PowerVS data about the same LPAR."""
        return run(ctx, "aix_lpar_identity", {"host": host},
                   lambda: LparIdentity(**ev.host(host).identity()))

    @mcp.tool(annotations=READ_ONLY)
    def aix_findings(ctx: Context, host: str | None = None, min_severity: Severity = "low",
                     finding_id: str | None = None, min_enabled_paths: int = 2,
                     used_pct: int = 90, limit: int = DEFAULT_LIMIT,
                     cursor: str | None = None) -> FindingsPage:
        """Storage, multipath, FC and VIOS findings with evidence, highest severity first.
        Whole estate when host is omitted. finding_id filters one type, e.g.
        path_not_enabled, too_few_paths, hcheck_disabled, fc_link_not_up,
        vfchost_not_logged_in, filesystem_used, check_missing."""
        args = {"host": host, "min_severity": min_severity, "finding_id": finding_id,
                "min_enabled_paths": min_enabled_paths, "used_pct": used_pct, "limit": limit}

        def go():
            floor = SEVERITY_ORDER[min_severity]
            cols = ev.select(host)
            items = [Finding(**f, evidence_age_hours=_age_hours(f["collected_at"]))
                     for c in cols for f in all_findings(c, min_enabled_paths, used_pct)
                     if SEVERITY_ORDER[f["severity"]] >= floor
                     and (finding_id is None or f["id"] == finding_id)]
            items.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.host, f.subject))
            return paged(FindingsPage, items, "aix_findings", args, limit, cursor, len(cols))
        return run(ctx, "aix_findings", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_path_health(ctx: Context, host: str | None = None, only_problems: bool = True,
                        min_enabled_paths: int = 2, limit: int = DEFAULT_LIMIT,
                        cursor: str | None = None) -> PathsPage:
        """Per-disk path counts (total, Enabled, Failed, other, ALUA-optimised) and the
        multipath driver. Whole estate when host is omitted. only_problems keeps disks
        with a non-Enabled path or fewer than min_enabled_paths Enabled paths."""
        args = {"host": host, "only_problems": only_problems,
                "min_enabled_paths": min_enabled_paths, "limit": limit}

        def go():
            cols = ev.select(host)
            items = []
            for c in cols:
                for d in c.get("D"):
                    bad = (d["failed"] or 0) + (d["other"] or 0)
                    few = (d["paths"] or 0) > 0 and (d["enabled"] or 0) < min_enabled_paths
                    if only_problems and not (bad or few):
                        continue
                    items.append(DiskPaths(
                        host=c.host, collected_at=c.collected_at,
                        evidence_age_hours=_age_hours(c.collected_at),
                        **{k: d[k] for k in ("disk", "vg", "driver", "paths", "enabled",
                                             "failed", "other", "optimised")}))
            return paged(PathsPage, items, "aix_path_health", args, limit, cursor, len(cols))
        return run(ctx, "aix_path_health", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_missing_checks(ctx: Context, host: str | None = None, limit: int = DEFAULT_LIMIT,
                           cursor: str | None = None) -> MissingPage:
        """Checks that did not answer (timeout, budget, refused) with the command to run
        by hand. Use it to say what is NOT known."""
        args = {"host": host, "limit": limit}

        def go():
            cols = ev.select(host)
            items = [MissingCheck(host=c.host, collected_at=c.collected_at,
                                  evidence_age_hours=_age_hours(c.collected_at),
                                  check=r["check"], status=r["status"], reason=r["reason"],
                                  command=r["command"])
                     for c in cols for r in c.get("C") if r["status"] in ("MISSING", "REFUSED")]
            return paged(MissingPage, items, "aix_missing_checks", args, limit, cursor, len(cols))
        return run(ctx, "aix_missing_checks", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_host_storage(ctx: Context, host: str,
                         sections: list[Section] | None = None) -> HostStorage:
        """Full storage evidence for one host. Ask only for the sections you need,
        e.g. ["disks","adapters"] or ["npiv_maps","vscsi_maps"] on a VIOS."""
        args = {"host": host, "sections": sections}

        def go():
            col = ev.host(host)
            data = to_dict(col)
            secs = {k: v for k, v in data.items() if k not in ("source", "header")}
            if sections:
                secs = {k: v for k, v in secs.items() if k in set(sections)}
            return HostStorage(host=col.host, collected_at=col.collected_at,
                               evidence_age_hours=_age_hours(col.collected_at),
                               header=data["header"], sections=secs)
        return run(ctx, "aix_host_storage", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_network(ctx: Context, host: str) -> HostNetwork:
        """Network state of one host from its newest collection: each Ethernet adapter
        (entstat -d: link or LAN state, speed, transmit/receive errors and drops, CRC,
        No Resource, hypervisor failures, VLAN, SEA state on a VIOS) and each interface
        (netstat -in: addresses, packets, errors), with network findings. Counters run since
        the adapter's elapsed time. Throughput history is in aix_perf_summary."""
        args = {"host": host}

        def go():
            col = ev.host(host)
            adapters = [EthernetAdapter(**e) for e in col.get("E")]
            interfaces = [NetInterface(**i) for i in col.get("I")]
            note = None
            if not adapters and not interfaces:
                note = ("no network records: collected by a collector older than 0.5 "
                        "(entstat/netstat added in 0.5), or the checks did not answer")
            return HostNetwork(host=col.host, collected_at=col.collected_at,
                               evidence_age_hours=_age_hours(col.collected_at),
                               adapters=adapters, interfaces=interfaces,
                               findings=[Finding(**f) for f in network_findings(col)], note=note)
        return run(ctx, "aix_network", args, go)

    def _hmc_cols(frame: str | None):
        cols = sorted(ev.hmcs().values(), key=lambda c: c.hmc)
        if not cols:
            raise ValueError("no HMC evidence (*.hk) in the evidence directory")
        return cols

    def _hmc_base(c) -> dict[str, Any]:
        return {"hmc": c.hmc, "collected_at": c.collected_at, "evidence_age_hours": _age_hours(c.collected_at)}

    @mcp.tool(annotations=READ_ONLY)
    def hmc_frames(ctx: Context, frame: str | None = None) -> HmcFramesPage:
        """EXPERIMENTAL. Managed systems (frames) from HMC evidence: model, serial, state and
        system firmware (installed, activated, accepted), with frame findings: state not
        Operating, firmware activated but not accepted, older than the estate's newest level,
        open serviceable events. For estates without IBM PAO (HMC below 11.2.1120.0)."""
        args = {"frame": frame}

        def go():
            items, finds = [], []
            for c in _hmc_cols(frame):
                items += [HmcFrame(**_hmc_base(c), **f) for f in c.get("S") if not frame or f["frame"] == frame]
                finds += [HmcFinding(**{k: v for k, v in f.items() if k not in ("hmc", "collected_at")},
                                     **_hmc_base(c)) for f in hmc_findings(c) if not frame or f["frame"] == frame]
            return HmcFramesPage(total=len(items), returned=len(items), next_cursor=None,
                                 hosts_considered=len(items), items=items, findings=finds)
        return run(ctx, "hmc_frames", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def hmc_lpars(ctx: Context, frame: str | None = None, limit: int = DEFAULT_LIMIT,
                  cursor: str | None = None) -> HmcLparsPage:
        """EXPERIMENTAL. LPARs and VIOS per frame from HMC evidence: id, state, OS level,
        profile, processor mode, entitlement, virtual CPUs, memory, and the matching aix-mcp
        host (joined on frame serial + partition id). Shows LPARs aix-mcp does not collect."""
        args = {"frame": frame, "limit": limit}

        def go():
            idents = [c.identity() for c in ev.select(None)]
            items = []
            for c in _hmc_cols(frame):
                join = aix_join(c.get("S"), idents)
                items += [HmcLpar(**_hmc_base(c), **r, aix_host=join.get((r["frame"], r["lpar_id"])))
                          for r in c.get("R") if not frame or r["frame"] == frame]
            return paged(HmcLparsPage, items, "hmc_lpars", args, limit, cursor, len(items))
        return run(ctx, "hmc_lpars", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def hmc_serviceable_events(ctx: Context, frame: str | None = None, status: str = "open",
                               limit: int = DEFAULT_LIMIT, cursor: str | None = None) -> HmcEventsPage:
        """EXPERIMENTAL. Hardware serviceable events from HMC evidence (lssvcevents -t hardware,
        last 7 days): problem number, SRC, status, first and last reported, text, FRU, LPAR.
        status: open (default), closed or all. Never opens or closes events."""
        if status not in ("open", "closed", "all"):
            raise ValueError("status must be open, closed or all")
        args = {"frame": frame, "status": status, "limit": limit}

        def go():
            items = []
            for c in _hmc_cols(frame):
                items += [HmcEvent(**_hmc_base(c), **w) for w in c.get("W")
                          if (not frame or w["frame"] == frame)
                          and (status == "all" or str(w["status"]).lower() == status)]
            return paged(HmcEventsPage, items, "hmc_serviceable_events", args, limit, cursor, len(items))
        return run(ctx, "hmc_serviceable_events", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_perf_summary(ctx: Context, host: str, days: int = 7, limit: int = DEFAULT_LIMIT,
                         cursor: str | None = None) -> PerfPage:
        """Daily performance summary for one host from its 5-minute history: CPU busy,
        physc against entitlement and virtual CPUs, run queue, memory, paging space, the
        busiest disks and the busiest network adapters (KB/s in and out, received frames
        dropped) (avg, p95, max per day). Oldest day first."""
        args = {"host": host, "days": days, "limit": limit}

        def go():
            items = [PerfDaySummary(**d) for d in ev.perf_days(host, days)[host]]
            return paged(PerfPage, items, "aix_perf_summary", args, limit, cursor, 1)
        return run(ctx, "aix_perf_summary", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_perf_top(ctx: Context, metric: PerfRankMetric = "physc_p95", days: int = 7,
                     limit: int = 10, cursor: str | None = None) -> PerfRankPage:
        """Rank every host by one performance metric over the last `days` days (each
        host's worst day), highest first. E.g. physc_p95 for CPU-hungry LPARs,
        pct_time_over_entitlement for LPARs living on borrowed capacity,
        pgsp_used_max for memory pressure, disk_busy_p95 for busy disks, net_kb_p95 for
        network throughput (busiest adapter, KB/s) and net_drops_day for received frames
        dropped."""
        args = {"metric": metric, "days": days, "limit": limit}
        names = {"physc": "physc", "cpu_busy": "cpu_busy_pct", "runq": "runq",
                 "mem_comp": "mem_comp_pct", "pgsp_used": "pgsp_used_pct",
                 "pgsp_pageout": "pgsp_pageout_per_s"}

        def value(d: dict[str, Any]) -> float | None:
            if metric == "pct_time_over_entitlement":
                return d.get("pct_time_over_entitlement")
            if metric == "disk_busy_p95":
                vals = [x["p95"] for x in d.get("busiest_disks", []) if x.get("p95") is not None]
                return max(vals) if vals else None
            if metric == "net_kb_p95":
                vals = [x["kb_total_per_s"]["p95"] for x in d.get("busiest_adapters", [])
                        if x["kb_total_per_s"].get("p95") is not None]
                return max(vals) if vals else None
            if metric == "net_drops_day":
                vals = [x["recv_drops_day"] for x in d.get("busiest_adapters", [])
                        if x.get("recv_drops_day") is not None]
                return max(vals) if vals else None
            name, stat = metric.rsplit("_", 1)
            return (d.get(names[name]) or {}).get(stat)

        def go():
            per_host = ev.perf_days(None, days)
            items = []
            for h, ds in per_host.items():
                scored = [(value(d), d) for d in ds]
                scored = [(v, d) for v, d in scored if v is not None]
                if not scored:
                    continue
                v, d = max(scored, key=lambda x: x[0])
                items.append(PerfRank(host=h, value=v, date=d["date"], entitled=d["entitled"],
                                      virtual_cpus=d["virtual_cpus"], days_considered=len(ds)))
            items.sort(key=lambda r: (-r.value, r.host))
            return paged(PerfRankPage, items, "aix_perf_top", args, limit, cursor,
                         len(per_host), metric=metric)
        return run(ctx, "aix_perf_top", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_perf_findings(ctx: Context, host: str | None = None, days: int = 7,
                          min_severity: Severity = "low", limit: int = DEFAULT_LIMIT,
                          cursor: str | None = None) -> PerfFindingsPage:
        """Performance observations from the daily history: CPU at the virtual CPU
        ceiling, long periods over entitlement, run queue, paging space use and I/O,
        computational memory, busy disks. Whole estate when host is omitted."""
        args = {"host": host, "days": days, "min_severity": min_severity, "limit": limit}

        def go():
            floor = SEVERITY_ORDER[min_severity]
            per_host = ev.perf_days(host, days)
            items = [PerfFinding(**f) for ds in per_host.values() for d in ds
                     for f in perf_findings(d) if SEVERITY_ORDER[f["severity"]] >= floor]
            items.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.host, f.summary))
            return paged(PerfFindingsPage, items, "aix_perf_findings", args, limit, cursor,
                         len(per_host))
        return run(ctx, "aix_perf_findings", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_changes(ctx: Context, host: str | None = None, since_hours: float = 24,
                    category: ChangeCategory | None = None, limit: int = DEFAULT_LIMIT,
                    cursor: str | None = None) -> ChangesPage:
        """What changed in the `since_hours` before each host's newest collection: moves
        to another frame (LPM or a restart elsewhere), partition id, AIX and VIOS level,
        disks and filesystems added, removed or resized, adapters, and entitlement,
        virtual CPUs and memory from the daily performance history. Whole estate when
        host is omitted. Compares with older runs kept by `aix-mcp collect --keep-days`;
        hosts with no older run are in hosts_without_history (unknown, not unchanged)."""
        args = {"host": host, "since_hours": since_hours, "category": category, "limit": limit}

        def go():
            if not 1 <= since_hours <= 24 * 92:
                raise ValueError("since_hours must be between 1 and 2208 (92 days)")
            cols = ev.select(host)
            perf = ev.perf_days(None, 92)
            items, changed, unchanged, no_hist = [], 0, 0, []
            for c in cols:
                r = host_changes(c, ev.history(c.host), perf.get(c.host, []), since_hours,
                                 lambda p: ev.older_run(p, False),
                                 lambda p: ev.older_run(p, True))
                found = [x for x in r["changes"] if category is None or x["category"] == category]
                if r["baseline_at"] is None:
                    no_hist.append(c.host)
                if found:
                    changed += 1
                elif r["baseline_at"] is not None:
                    unchanged += 1
                age = _age_hours(c.collected_at)
                items += [Change(host=c.host, collected_at=c.collected_at, evidence_age_hours=age,
                                 baseline_at=r["baseline_at"], **x) for x in found]
            note = None
            if no_hist:
                note = (f"{len(no_hist)} host(s) have no older collection to compare with; "
                        "their changes are unknown. History builds up as `aix-mcp collect` runs.")
            return paged(ChangesPage, items, "aix_changes", args, limit, cursor, len(cols),
                         note=note, since_hours=since_hours, hosts_changed=changed,
                         hosts_unchanged=unchanged, hosts_without_history=no_hist[:200])
        return run(ctx, "aix_changes", args, go)

    @mcp.tool(annotations=READ_ONLY)
    def aix_inventory(ctx: Context, host: str | None = None, since_hours: float = 24,
                      changed_only: bool = False, limit: int = DEFAULT_LIMIT,
                      cursor: str | None = None) -> InventoryPage:
        """Daily inventory: one row per host with frame serial and model (and frame name
        when frame_names.csv exists), partition, AIX/VIOS level, system firmware, the VIOS
        serving a client LPAR, entitlement, virtual CPUs, memory, paging space use and
        disks. `changes` gives before/after for each configuration item that differs from
        the run `since_hours` earlier. changed_only keeps hosts with a change. Hosts with
        no older run are in hosts_without_history (unknown, not unchanged)."""
        args = {"host": host, "since_hours": since_hours, "changed_only": changed_only,
                "limit": limit}

        def go():
            if not 1 <= since_hours <= 24 * 92:
                raise ValueError("since_hours must be between 1 and 2208 (92 days)")
            hosts = ev.hosts()
            if host:
                ev.host(host)
            rows = build_inventory(hosts, ev.history, lambda p: ev.older_run(p, True),
                                   ev.perf_days(None, 92), since_hours,
                                   frame_names(ev.directory))
            if host:
                rows = [r for r in rows if r["host"] == host]
            no_hist = [r["host"] for r in rows if r["baseline_at"] is None and not r["changes"]]
            changed = sum(1 for r in rows if r["changes"])
            unchanged = len(rows) - changed - len(no_hist)
            items = [InventoryRow(**r, evidence_age_hours=_age_hours(r["collected_at"]))
                     for r in rows if r["changes"] or not changed_only]
            note = None
            if no_hist:
                note = (f"{len(no_hist)} host(s) have no older collection to compare with; "
                        "their changes are unknown.")
            return paged(InventoryPage, items, "aix_inventory", args, limit, cursor, len(rows),
                         note=note, since_hours=since_hours, hosts_changed=changed,
                         hosts_unchanged=unchanged, hosts_without_history=no_hist[:200],
                         mapped_without_evidence=mapped_without_evidence(hosts)[:200])
        return run(ctx, "aix_inventory", args, go)

    def status_rows():
        perf = {h: days[-1] for h, days in ev.perf_days(None, 1).items() if days}
        return status_compute(ev.hosts(), perf, load_state(ev.directory), stale_hours)

    def status_page(which, model, page, tool, status, host, limit, cursor):
        args = {"status": status, "host": host, "limit": limit}

        def go():
            rows = status_rows()
            sel = [r for r in status_view(rows, which)
                   if (status is None or r[which]["status"] == status)
                   and (host is None or r["host"] == host)]
            if host and not sel:
                raise ValueError(f"no status for host {host!r}; call {tool} without host")
            items = [model(host=r["host"], collected_at=r["collected_at"],
                           evidence_age_hours=r["evidence_age_hours"], **r[which]) for r in sel]
            return paged(page, items, tool, args, limit, cursor, len(rows),
                         **status_counts(rows, which))
        return go

    @mcp.tool(annotations=READ_ONLY)
    def aix_collection_status(ctx: Context, status: Literal["red", "amber", "green"] | None = None,
                              host: str | None = None, limit: int = DEFAULT_LIMIT,
                              cursor: str | None = None) -> CollectionPage:
        """Did we get good data from each host? One line per host, red first.
        RED: last collection failed (unreachable, timed out), backed off, no or stale
        evidence. AMBER: partial collection or checks that did not answer. GREEN:
        complete and fresh. This is about the data pipeline, not the host's health:
        use aix_host_health for that. Counts cover the whole estate."""
        return run(ctx, "aix_collection_status", {"status": status, "host": host, "limit": limit},
                   status_page("collection", CollectionStatus, CollectionPage,
                               "aix_collection_status", status, host, limit, cursor))

    @mcp.tool(annotations=READ_ONLY)
    def aix_host_health(ctx: Context,
                        status: Literal["red", "amber", "unknown", "green"] | None = None,
                        host: str | None = None, limit: int = DEFAULT_LIMIT,
                        cursor: str | None = None) -> HealthPage:
        """What does the evidence say about each host? One line per host, red first.
        RED: high findings (e.g. a disk with no working path). AMBER: medium findings.
        UNKNOWN: no or stale evidence, so health cannot be judged (never call it
        healthy). GREEN: nothing at medium or above. Counts cover the whole estate."""
        return run(ctx, "aix_host_health", {"status": status, "host": host, "limit": limit},
                   status_page("health", HostHealth, HealthPage, "aix_host_health",
                               status, host, limit, cursor))

    @mcp.resource("aix-mcp://about")
    def about() -> str:
        """What this server is and what it will never do."""
        return (f"aix-mcp {__version__}: read-only AIX guest-OS evidence server. "
                f"No command execution tools. Evidence directory: {ev.directory}")

    return mcp


def main_serve(evidence_dir: str | None = None, audit_log_path: str | None = None,
               stale_hours: float | None = None) -> None:
    directory = evidence_dir or os.environ.get("AIX_MCP_EVIDENCE_DIR") or "./evidence"
    build_server(directory, audit_log_path, stale_hours).run(transport="stdio")
