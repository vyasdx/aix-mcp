"""Typed tool outputs. Every tool publishes an outputSchema built from these models,
so code-generating clients get exact field names and types.

Bump SCHEMA_VERSION when a field is renamed or removed (adding a field is not a bump).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1"

Severity = Literal["info", "low", "medium", "high"]
Section = Literal[
    "checks", "mounts", "filesystems", "exports", "disks", "paths", "target_ports",
    "adapters", "fc_links", "npiv_maps", "vscsi_maps", "npiv_ports", "notes", "microcode",
    "ethernet", "interfaces",
]


class Evidenced(BaseModel):
    host: str
    collected_at: str = Field(description="UTC time the collector ran, YYYYMMDDTHHMMSSZ")
    evidence_age_hours: float | None = Field(
        description="Hours between collection and this answer. Say it when you answer.")


class LparIdentity(BaseModel):
    schema_version: str = SCHEMA_VERSION
    host: str
    role: str = Field(description="LPAR or VIOS")
    partition_id: int | None = Field(description="From uname -L; HMC LPAR id")
    partition_name: str | None
    machine_type_model: str | None = Field(description="e.g. 9105-42A; HMC managed system MTM")
    machine_serial: str | None = Field(description="HMC managed system serial")
    oslevel: str | None
    ioslevel: str | None = Field(description="VIOS level, VIOS only")
    firmware: str | None = Field(default=None, description=(
        "System firmware the frame is running, e.g. 'FW1120.01 (OF1120_190)' "
        "(lsmcode -c); None before collector 0.4"))


class HostInfo(Evidenced):
    role: str
    partition_id: int | None
    partition_name: str | None
    machine_type_model: str | None
    machine_serial: str | None
    oslevel: str | None
    ioslevel: str | None
    firmware: str | None = Field(default=None, description="System firmware (lsmcode -c)")
    multipath: str | None = Field(description="Drivers detected, e.g. 'AIX-PCM PowerPath'")
    checks: str | None = Field(description="total=N ok=N missing=N na=N")


class Finding(Evidenced):
    id: str = Field(description="Stable finding type, e.g. path_not_enabled, too_few_paths")
    severity: Severity
    subject: str = Field(description="Disk, adapter, mount point or check the finding is about")
    summary: str
    evidence: dict[str, Any] = Field(description="Record fields the finding is based on")


class DiskPaths(Evidenced):
    disk: str
    vg: str | None
    driver: str | None = Field(description="AIX PCM, SDDPCM, PowerPath pseudo, non-MPIO, ...")
    paths: int | None
    enabled: int | None
    failed: int | None
    other: int | None = Field(description="Paths neither Enabled nor Failed (Missing, Defined, ...)")
    optimised: int | None = Field(description="ALUA optimised paths (lsmpio), AIX PCM only")


class MissingCheck(Evidenced):
    check: str
    status: Literal["MISSING", "REFUSED"]
    reason: str | None
    command: str | None = Field(description="Run this by hand if the data is needed")


class Page(BaseModel):
    schema_version: str = SCHEMA_VERSION
    total: int = Field(description="Matching items before paging")
    returned: int
    next_cursor: str | None = Field(
        description="Pass back as cursor, with the same other arguments, for the next page")
    hosts_considered: int
    note: str | None = Field(default=None, description="Hint, e.g. how to narrow a big result")


class HostsPage(Page):
    items: list[HostInfo]


class FindingsPage(Page):
    items: list[Finding]


class PathsPage(Page):
    items: list[DiskPaths]


class MissingPage(Page):
    items: list[MissingCheck]


class Stat(BaseModel):
    avg: float | None
    p95: float | None
    max: float | None


class DiskBusy(Stat):
    disk: str


class NetAdapter(BaseModel):
    adapter: str = Field(description="entN (physical, virtual or SEA)")
    kb_in_per_s: Stat
    kb_out_per_s: Stat
    kb_total_per_s: Stat = Field(description="In + out, KB per second")
    recv_drops_per_s: Stat
    recv_drops_day: int | None = Field(description="Estimated received frames dropped that day")


class PerfDaySummary(BaseModel):
    host: str
    date: str = Field(description="YYYY-MM-DD (host local time of the recording)")
    interval_s: int | None = Field(description="Seconds between snapshots, 300 by default")
    snapshots: int
    cpu_busy_pct: Stat | None = Field(description="100 - idle, logical CPU view")
    cpu_wait_pct: Stat | None
    physc: Stat | None = Field(description="Physical processors consumed")
    entitled: float | None = Field(description="Entitled capacity (EC)")
    virtual_cpus: float | None
    logical_cpus: float | None
    pct_time_over_entitlement: float | None = Field(
        description="Share of snapshots with physc above EC (uncapped borrowing)")
    physc_peak_hour: str | None = Field(description="Hour (HH) with the highest average physc")
    runq: Stat | None
    memory_mb: int | None
    mem_comp_pct: Stat | None = Field(description="Computational memory %")
    pgsp_used_pct: Stat | None = Field(description="Paging space used %")
    pgsp_pageout_per_s: Stat | None
    busiest_disks: list[DiskBusy] = Field(description="Top disks by %busy p95")
    busiest_adapters: list[NetAdapter] = Field(
        default_factory=list,
        description="Top network adapters by KB/s in+out p95 (recording LAN section). Link state, "
                    "speed and error counters are not in the recording")


class PerfPage(Page):
    items: list[PerfDaySummary]


ChangeCategory = Literal["frame", "partition", "os", "firmware", "disk", "filesystem",
                         "adapter", "cpu", "memory"]


class Change(Evidenced):
    baseline_at: str | None = Field(
        description="Older collection compared with collected_at; None for performance-only "
                    "changes on a host with no older collection")
    category: ChangeCategory
    change: str = Field(description="e.g. frame_move, oslevel, ioslevel, firmware, "
                                    "microcode, disk_added, "
                                    "disk_removed, filesystem_resized, entitled, virtual_cpus")
    subject: str
    before: Any = None
    after: Any = None
    seen_at: str = Field(description="First collection (or performance day) showing the change")
    summary: str


class ChangesPage(Page):
    since_hours: float = Field(description="Window before each host's newest collection")
    hosts_changed: int
    hosts_unchanged: int = Field(description="Hosts with an older run to compare and no change")
    hosts_without_history: list[str] = Field(
        description="No older collection to compare with: changes unknown, never 'unchanged'")
    items: list[Change]


PerfRankMetric = Literal[
    "physc_p95", "physc_max", "cpu_busy_p95", "pct_time_over_entitlement", "runq_p95",
    "mem_comp_max", "pgsp_used_max", "pgsp_pageout_p95", "disk_busy_p95",
    "net_kb_p95", "net_drops_day",
]


class PerfRank(BaseModel):
    host: str
    value: float
    date: str = Field(description="Day the value was reached")
    entitled: float | None
    virtual_cpus: float | None
    days_considered: int


class PerfRankPage(Page):
    metric: str
    items: list[PerfRank]


class PerfFinding(BaseModel):
    host: str
    id: str = Field(description="perf_vcpu_ceiling, perf_over_entitlement, perf_low_utilisation, "
                                "perf_run_queue, perf_paging_space_io, perf_paging_space_used, "
                                "perf_computational_memory, perf_disk_busy, perf_net_recv_drops")
    severity: Severity
    subject: str
    summary: str
    evidence: dict[str, Any]


class PerfFindingsPage(Page):
    items: list[PerfFinding]


class HostStorage(Evidenced):
    schema_version: str = SCHEMA_VERSION
    header: dict[str, str]
    sections: dict[str, list[dict[str, Any]]] = Field(
        description="Record lists by section name; layout in collectors/aix_storage_paths.ksh")



class EthernetAdapter(BaseModel):
    adapter: str
    device_type: str | None
    link: str | None = Field(description="Up/Down (physical), LAN_OPERATIONAL (virtual)")
    speed: str | None = Field(description="Media speed running, physical adapters only")
    tx_errors: int | None
    rx_errors: int | None
    tx_dropped: int | None
    rx_dropped: int | None
    crc_errors: int | None
    no_resource: int | None
    hyp_send_fail: int | None
    hyp_recv_fail: int | None
    pvid: int | None = Field(description="Port VLAN ID (virtual Ethernet)")
    sea_state: str | None = Field(description="SEA high-availability state (VIOS), e.g. PRIMARY")
    elapsed: str | None = Field(description="Counters run since this long ago (entstat)")


class NetInterface(BaseModel):
    interface: str
    mtu: int | None
    addresses: str | None
    ipkts: int | None
    ierrs: int | None
    opkts: int | None
    oerrs: int | None
    coll: int | None


class HostNetwork(Evidenced):
    schema_version: str = SCHEMA_VERSION
    adapters: list[EthernetAdapter]
    interfaces: list[NetInterface]
    findings: list[Finding]
    note: str | None = Field(default=None, description="E.g. why no network records exist")


class HmcEvidenced(BaseModel):
    hmc: str
    collected_at: str
    evidence_age_hours: float | None


class HmcFrame(HmcEvidenced):
    frame: str
    type_model: str | None
    serial: str | None
    state: str | None = Field(description="Operating, Standby, Error, No Connection, ...")
    fw_installed: str | None
    fw_activated: str | None = Field(description="Firmware the frame runs now")
    fw_accepted: str | None = Field(description="Permanent side; differs from activated until accepted")


class HmcLpar(HmcEvidenced):
    frame: str
    lpar: str
    lpar_id: int | None
    env: str | None = Field(description="aixlinux, vioserver, os400")
    state: str | None
    os_version: str | None
    curr_profile: str | None
    proc_mode: str | None
    entitled: float | None
    vcpus: int | None
    mem_mb: int | None
    aix_host: str | None = Field(description="aix-mcp host matched on serial + partition id, if any")


class HmcEvent(HmcEvidenced):
    problem_num: str | None
    frame: str
    refcode: str | None = Field(description="SRC / reference code")
    status: str | None = Field(description="Open or Closed")
    created: str | None
    last_reported: str | None
    text: str | None
    fru: str | None
    lpar: str | None


class HmcFinding(HmcEvidenced):
    frame: str
    id: str = Field(description="hmc_open_serviceable_event, hmc_frame_state, hmc_firmware_not_accepted, "
                                "hmc_firmware_behind, hmc_lpar_state")
    severity: Severity
    subject: str
    summary: str
    evidence: dict[str, Any]


class HmcFramesPage(Page):
    experimental: str = Field(default="HMC tools are EXPERIMENTAL: layout [ASSUMED] until tested on a real HMC")
    items: list[HmcFrame]
    findings: list[HmcFinding]


class HmcLparsPage(Page):
    experimental: str = Field(default="HMC tools are EXPERIMENTAL: layout [ASSUMED] until tested on a real HMC")
    items: list[HmcLpar]


class HmcEventsPage(Page):
    experimental: str = Field(default="HMC tools are EXPERIMENTAL: layout [ASSUMED] until tested on a real HMC")
    items: list[HmcEvent]


class CollectionStatus(BaseModel):
    host: str
    status: Literal["red", "amber", "green"] = Field(
        description="Did we get good data? red: failed, backed off, no or stale evidence; "
                    "amber: partial or checks did not answer; green: complete and fresh")
    reasons: list[str] = Field(description="Why it is red or amber, most serious first")
    collected_at: str | None = Field(description="UTC time of the newest storage evidence")
    evidence_age_hours: float | None
    last_attempt: str | None = Field(description="Last `aix-mcp collect` attempt (UTC), if any")
    last_collection: str | None = Field(
        description="ok, partial, failed or None when not collected by `aix-mcp collect`")


class CollectionPage(Page):
    red: int = Field(description="Hosts red in the whole estate")
    amber: int
    green: int
    items: list[CollectionStatus]


class HostHealth(BaseModel):
    host: str
    status: Literal["red", "amber", "unknown", "green"] = Field(
        description="What the data says. unknown: no or stale evidence, never read as healthy")
    reasons: list[str]
    collected_at: str | None
    evidence_age_hours: float | None
    high: int
    medium: int
    low: int


class HealthPage(Page):
    red: int = Field(description="Hosts red in the whole estate")
    amber: int
    unknown: int
    green: int
    items: list[HostHealth]


class InventoryChange(BaseModel):
    field: str = Field(description="Configuration item, e.g. machine_serial, oslevel, entitled")
    before: Any
    after: Any


class InventoryRow(Evidenced):
    role: str
    frame_name: str | None = Field(
        description="From frame_names.csv in the evidence directory (serial,name); AIX "
                    "itself knows only the frame serial")
    machine_type_model: str | None
    machine_serial: str | None
    partition_id: int | None
    partition_name: str | None
    vios: str | None = Field(description="Client LPAR: the VIOS on the same frame that map an "
                                         "NPIV or vSCSI adapter to it")
    vios_clients: int | None = Field(description="VIOS: number of client partitions mapped")
    oslevel: str | None
    ioslevel: str | None
    firmware: str | None
    entitled: float | None = Field(description="Entitled capacity, newest performance day")
    virtual_cpus: float | None
    memory_mb: int | None
    paging_used_pct_max: float | None = Field(description="Paging space used %, daily maximum")
    disks: int | None
    disk_gb: float | None
    filesystems: int | None
    perf_date: str | None = Field(description="Day the CPU, memory and paging values come from")
    baseline_at: str | None = Field(
        description="Older collection compared with; None: nothing to compare (changes unknown)")
    changes: list[InventoryChange] = Field(
        description="Configuration items that differ from the baseline: before and after")


class InventoryPage(Page):
    since_hours: float
    hosts_changed: int
    hosts_unchanged: int
    hosts_without_history: list[str] = Field(
        description="No older collection: changes unknown, never 'unchanged'")
    mapped_without_evidence: list[str] = Field(
        description="Client LPARs named in a VIOS mapping that have no evidence of their own")
    items: list[InventoryRow]
