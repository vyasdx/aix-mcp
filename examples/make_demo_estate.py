"""Build a synthetic demo estate for aix-mcp: five hosts on two frames, with today's
timestamps, a few days of history and daily performance data.

Every name, serial, WWPN and PVID here is made up (host-NN, vios-NN, SYN serials).
Real lab hosts can be collected into the same folder with ``aix-mcp collect``.

    python examples/make_demo_estate.py OUT_DIR [--days 7]
    aix-mcp serve OUT_DIR

Re-run it on the day of a demo so the evidence is fresh. It replaces only the synthetic
hosts' folders and leaves other hosts in OUT_DIR alone.

Scenarios:
  host-01  storage: a failed path, an FC link down, a concurrent VG with single_path
           reserve, /data01 at 97%; moved frames (LPM, so its firmware changed) and
           was updated overnight; disk and filesystem grew
  host-02  performance: CPU at the virtual CPU ceiling and a long run queue;
           entitlement raised two days ago; storage healthy
  host-03  capacity and patching: /oracle at 99%, a disk added today, an older TL,
           system firmware installed but not accepted, one hung check; paging space use
  vios-01  NPIV client not logged in, an FC port without NPIV fabric support
  vios-02  healthy partner VIOS on a different VIOS level from vios-01
"""

from __future__ import annotations

import argparse
import math
import random
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOSTS = ("host-01", "host-02", "host-03", "vios-01", "vios-02")
FW_A = "FW1060.51 (ML1060_096)"          # frame SYN0001
FW_B_PERM, FW_B_TEMP = "FW1060.51 (ML1060_096)", "FW1060.60 (ML1060_112)"  # frame SYN0002


def ts(t: datetime) -> str:
    return t.strftime("%Y%m%dT%H%M%SZ")


class Run:
    """One collector run, written in the order the 0.4 collector writes it."""

    def __init__(self, host: str, role: str, at: datetime, oslevel: str, part: int,
                 serial: str, fw: tuple[str, str, str]):
        self.lines: list[str] = []
        self.checks: list[str] = []
        self.host, self.serial = host, serial
        self.h("collector|aix_storage_paths.ksh")
        self.h("version|0.4")
        self.h(f"host|{host}")
        self.h(f"role|{role}")
        self.h(f"collected_at|{ts(at)}")
        self.c("oslevel", "oslevel -s")
        self.h(f"oslevel|{oslevel}")
        self.c("uname", "uname -L")
        self.h(f"lpar|{part} {host}")
        self.c("sys0", "lsattr -El sys0 -a modelname -a systemid -F value")
        self.h(f"model_serial|IBM,9105-42A IBM,{serial}")
        self.h("options|timeout=10 budget=120 quick=0")
        self.h("commands_not_found|-")
        perm, temp, booted = fw
        self.c("fw_system", "lsmcode -c")
        self.h(f"firmware_permanent|{perm}")
        self.h(f"firmware_temporary|{temp}")
        self.h(f"firmware_booted|{booted}")
        self.h(f"firmware|{temp if booted == 'temporary' else perm}")
        if perm != temp:
            self.o("firmware", f"temporary side {temp} differs from permanent side {perm} "
                               "(update installed, not yet accepted)")

    def h(self, s): self.lines.append(f"H|{s}")
    def o(self, subj, note): self.lines.append(f"O|{subj}|{note}")
    def add(self, rec, *f): self.lines.append("|".join((rec,) + tuple(str(x) for x in f)))

    def c(self, name, cmd, status="OK", secs="0.050", reason="-"):
        rc = "0" if status == "OK" else "-" if status in ("MISSING", "NA") else "1"
        if status == "NA":
            secs, cmd = "0", "-"
        self.checks.append(status)
        self.lines.append(f"C|{name}|{status}|{secs}|{rc}|{reason}|{cmd}")

    def filesystems(self, fs: list[tuple[str, str, int, int]]):
        """fs: (mountpoint, lv, size_mb, used_pct)"""
        self.c("mount", "mount")
        for mp, lv, _, _ in fs:
            self.add("M", mp, f"/dev/{lv}", "jfs2", "local", "-", "capacity")
        self.add("M", "/proc", "/proc", "procfs", "pseudo", "-", "not read")
        self.c("df_local", "df -k " + " ".join(f[0] for f in fs))
        for mp, _, size, used in fs:
            self.add("F", mp, size, round(size * (100 - used) / 100), used, "local")
        self.c("nfs_subsys", "lssrc -g nfs")
        self.c("exportfs", "-", "NA", reason="no /etc/exports or /etc/xtab")
        self.h("nfs_server|no exports=0")

    def finish(self, elapsed: float) -> str:
        n = len(self.checks)
        ok, miss, na = (self.checks.count(s) for s in ("OK", "MISSING", "NA"))
        self.h(f"elapsed_s|{elapsed}")
        self.h(f"checks|total={n} ok={ok} missing={miss} na={na}")
        return "\n".join(self.lines) + "\n"


VETH = "Virtual I/O Ethernet Adapter (l-lan)"


def network(r, ents, ifs):
    """ents: E fields after the adapter name; ifs: I fields (collector 0.5 entstat/netstat)."""
    for e in ents:
        r.c(f"entstat_{e[0]}", f"entstat -d {e[0]}", secs="0.020")
        r.add("E", *e)
        if e[2] not in ("Up", "LAN_OPERATIONAL", "-"):
            r.o("network", f"Ethernet adapter not up: {e[0]} link {e[2]}")
    r.c("netstat_in", "netstat -in", secs="0.020")
    for i in ifs:
        r.add("I", *i)


def client_lpar(host, at, *, oslevel, part, serial, fw, fs, disks, fc, scsi_down=(),
                hung=None, fc_recov=None, extra_notes=(), ents=None, ifs=None):
    """disks: (name, vg, pvid, size_mb, failed_on_fscsi1, single_path, reserve, hcheck)"""
    r = Run(host, "LPAR", at, oslevel, part, serial, fw)
    r.filesystems(fs)
    r.c("disks", "lsdev -Cc disk -F name:status:location:description", secs="0.090")
    for x in ("lspv", "lspath", "lsmpio", "lsmpio -ar"):
        r.c(x.replace(" -ar", "_ar"),
            x if x != "lspath" else "lspath -F name:parent:connection:path_status:status")
    r.c("mdd", "manage_disk_drivers -l")
    r.c("disk_attrs", "dattr", secs="0.400")
    for i, d in enumerate(disks):
        name = d[0]
        if hung == name:
            r.c(f"size_{name}", f"bootinfo -s {name}", "MISSING", "3.004",
                "no answer in 3s (slow, hung or stale); abandoned, check by hand")
        else:
            r.c(f"size_{name}", f"bootinfo -s {name}", secs="0.020")
    r.c("thirdparty_mp", "-", "NA", reason="no PowerPath, SDDPCM, HDLM or DMP commands found")
    lun = lambda i: "0" if i == 0 else f"{i}000000000000"
    for i, (name, vg, pvid, size, failed, single, reserve, hck) in enumerate(disks):
        r.add("P", name, "fscsi0", f"500507680130aa01,{lun(i)}", "Available", "Enabled")
        if not single:
            r.add("P", name, "fscsi1", f"500507680130aa02,{lun(i)}", "Available",
                  "Failed" if failed else "Enabled")
        paths, en = (1, 1) if single else (2, 1 if failed else 2)
        if failed:
            r.o(name, "1 failed and 0 other non-enabled path(s) of 2")
        if single:
            r.o(name, "only one path")
        if hck == 0:
            r.o(name, "hcheck_interval=0: failed paths are not health-checked back")
        r.add("D", name, "Available",
              f"U9105.42A.{serial[2:]}-V{fc['part']}-C10-T1-W500507680130AA01-L{lun(i)}",
              vg, pvid, size if hung != name else "-", "PCM/friend/fcpother",
              "round_robin" if single else "shortest_queue", reserve,
              16 if single else 32, hck, paths, en, 1 if failed else 0, 0,
              "-" if single else 1, "AIX PCM", "MPIO FC 2145")
        if "concurrent" in vg and reserve == "single_path":
            r.o(name, "concurrent VG member with reserve_policy=single_path")
    r.h("multipath|AIX-PCM")
    for n, fs_ in enumerate(("fscsi0", "fscsi1")):
        wwpn = f"10000090FA{fc['wwpn']}{n + 1:02d}"
        down = fs_ in scsi_down
        r.add("T", fs_, wwpn, "Down" if down else "Up", f"500507680130aa0{n + 1}",
              0 if down else len(disks), 0, len(disks) if down else 0, 0, f"0x0{n + 1}0100")
    r.c("adapters", "lsdev -Cc adapter -F name:status:location:description", secs="0.080")
    r.c("fc_attrs", "aattr", secs="0.300")
    for n in (0, 1):
        recov = (fc_recov or {}).get(f"fcs{n}", ("fast_fail", "yes"))
        r.add("A", f"fcs{n}", "Available", f"U9105.42A.{serial[2:]}-V{fc['part']}-C1{n}-T1",
              "virtual fc (NPIV client)", f"10000090FA{fc['wwpn']}{n + 1:02d}", f"fscsi{n}",
              recov[0], recov[1], "Virtual Fibre Channel Client Adapter")
        if recov[0] != "fast_fail":
            r.o(f"fscsi{n}", f"fc_err_recov={recov[0]} (fast_fail is the usual setting "
                             "with multipath)")
        if recov[1] != "yes":
            r.o(f"fscsi{n}", f"dyntrk={recov[1]} (yes lets paths survive fabric N_Port ID "
                             "changes)")
    for n in (0, 1):
        r.c(f"fcstat_fcs{n}", f"fcstat fcs{n}", secs="0.300")
        r.add("L", f"fcs{n}", "64 GBIT", "Fabric", "none")
    network(r, ents or [("ent0", VETH, "LAN_OPERATIONAL", "-", 0, 0, 0, 0, 0, 0, 0, 0, 100, "-",
                         "21 days 4 hours")],
            ifs or [("en0", 1500, f"10.20.0.{part}", 9100000, 0, 8800000, 0, 0)])
    r.c("microcode", "lsmcode -A", secs="0.400")
    r.c("vios", "-", "NA", reason="not a VIOS (no /usr/ios/cli/ioscli)")
    for s, n in extra_notes:
        r.o(s, n)
    return r.finish(4.2)


def vios(host, at, *, part, ioslevel, maps, ports, fw, sea_state="PRIMARY", crc=0):
    """maps: (vfchost, slot, client_id, client, status, fcs); ports: (fcs, fabric)"""
    r = Run(host, "VIOS", at, "7300-03-00-0000", part, "02SYN0001", fw)
    r.c("ioslevel", "ioslevel")
    r.h(f"ioslevel|{ioslevel}")
    r.filesystems([("/", "hd4", 2048, 22), ("/var", "hd9var", 4096, 41),
                   ("/home", "hd1", 10240, 8)])
    r.c("disks", "lsdev -Cc disk -F name:status:location:description", secs="0.090")
    r.add("D", "hdisk0", "Available", f"U78D3.ND1.SYN0001-P1-C49-T1-L{part}-L0", "rootvg",
          f"00aa00000000000{part}", 285696, "-", "-", "-", "-", "-", 0, 0, 0, 0, "-",
          "non-MPIO", "SAS Disk Drive")
    r.h("multipath|none detected")
    r.c("adapters", "lsdev -Cc adapter -F name:status:location:description", secs="0.080")
    base = "C2" if part == 1 else "C7"
    for n in (0, 1):
        r.add("A", f"fcs{n}", "Available", f"U78D3.ND1.SYN0001-P1-{base}-T{n + 1}", "fc",
              f"10000090FB0{part}000{n + 1}", f"fscsi{n}", "fast_fail", "yes",
              "PCIe3 4-Port 32Gb FC Adapter")
    for vf, slot, *_ in maps:
        r.add("A", vf, "Available", f"U9105.42A.SYN0001-V{part}-C{slot}",
              "vfchost (VIOS NPIV server)", "-", "-", "-", "-", "Virtual FC Server Adapter")
    # physical port, its trunk adapter and the SEA that bridges VLAN 100 for the clients
    network(r, [("ent0", "PCIe3 2-Port 25/10Gb NIC & RoCE SR/Cu Adapter", "Up",
                 "25000 Mbps Full Duplex", 0, crc, 0, 0, crc, 0, 0, 0, "-", "-", "40 days 2 hours"),
                ("ent4", VETH, "LAN_OPERATIONAL", "-", 0, 0, 0, 0, 0, 0, 0, 0, 100, "-",
                 "40 days 2 hours"),
                ("ent5", "Shared Ethernet Adapter", "Up", "-", 0, 0, 0, 0, 0, 0, 0, 0, 100,
                 sea_state, "40 days 2 hours")],
            [("en5", 1500, f"10.20.0.20{part}", 52000000, 0, 49000000, 0, 0)])
    r.c("microcode", "lsmcode -A", secs="0.400")
    for n in (0, 1):
        r.add("U", f"fcs{n}", "7710812214105106.070115")
    r.add("U", "hdisk0", "SYN1.0000")
    r.c("lsmap_npiv", "ioscli lsmap -all -npiv -fmt :", secs="0.600")
    for vf, slot, cid, cname, status, fcs in maps:
        ok = status == "LOGGED_IN"
        r.add("N", vf, f"U9105.42A.SYN0001-V{part}-C{slot}", cid, cname, "AIX", status, fcs,
              f"U78D3.ND1.SYN0001-P1-{base}-T{int(fcs[-1]) + 1}", 1 if ok else 0,
              "a<LOGGED_IN,STRIP_MERGE>" if ok else "4<NOT_MAPPED,NOT_CONNECTED>",
              fcs if ok else "-", f"U9105.42A.SYN0001-V{cid}-C1{part - 1}" if ok else "-")
        if not ok:
            r.o("vios", f"vfchost not logged in: {vf} client {cid} ({cname}) status {status}")
    r.c("lsnports", "ioscli lsnports", secs="0.200")
    for fcs, fabric in ports:
        r.add("Q", fcs, f"U78D3.ND1.SYN0001-P1-{base}-T{int(fcs[-1]) + 1}", fabric, 64,
              62 if fabric else 64, 2048, 2032 if fabric else 2048)
        if not fabric:
            r.o("vios", f"FC port without NPIV fabric support: {fcs} fabric=0")
    return r.finish(3.1)


# ---------------------------------------------------------------- performance (nmon CSV)

def nmon_day(host, day: datetime, *, ent, vp, lcpu, base, peak, runq_peak, comp, pgsp,
             pageout, disks, seed, lan=()):
    """lan: (adapter, peak KB/s in+out, peak received frames dropped per second)."""
    rnd = random.Random(seed)
    head = [
        "AAA,progname,PTX:in,", "AAA,version,v1,", f"AAA,host,{host},", "AAA,AIX,7.3.4.0,",
        f"AAA,date,{day:%d-%b-%Y},", "AAA,time,00:00:00,", "AAA,interval,300,",
        "AAA,snapshots,288,", f"AAA,cpus,{lcpu},",
        "CPU_ALL,CPU Total ,User%,Sys%,Wait%,Idle%,CPUs,",
        ("LPAR,LPAR Stats,PhysicalCPU,VirtualCPUs,LogicalCPUs,poolCPUS,entitled,weight,"
         "poolIdle,UsedAllCPU%,UsedPoolCPU%,SharedCPU,"),
        ("MEMREAL,Real Memory Statistics,Size 4k pages,free frames 4k,%pinned,%comp,"
         "%noncomp,%client,"),
        ("MEMVIRT,PgSp / Virtual Memory Statistics,PageSpace,%free,%used,pagein,pageout,"
         "pgspgin,pgspgout,sio,totfaults,steal,"),
        ("PROC,Processes ,Runnable,Swap-in,pswitch,syscall,read,write,fork,exec,loadavg,"
         "utilavg,numprocs,"),
        "DISKBUSY,Disk %Busy ," + ",".join(d for d, _ in disks) + ",",
    ]
    if lan:  # same column order as topasout: all kbytesout, all kbytesin, then recvdrops
        head.append("LAN,LAN Interfaces Statistics,"
                    + ",".join(f"{a}/kbytesout" for a, _, _ in lan) + ","
                    + ",".join(f"{a}/kbytesin" for a, _, _ in lan) + ","
                    + ",".join(f"{a}/recvdrops" for a, _, _ in lan) + ",")
    out = list(head)
    for i in range(288):
        t = f"T{i + 1:04d}"
        hour = i / 12
        # business-day curve: low at night, peak 10:00-16:00
        load = 0.5 + 0.5 * math.sin(math.pi * max(0.0, min(1.0, (hour - 7) / 11)))
        load = load if 7 <= hour <= 18 else 0.15
        physc = min(vp, max(0.05, base + (peak - base) * load + rnd.uniform(-0.05, 0.05)))
        busy = min(99.0, 100 * physc / vp)
        usr, sys_ = round(busy * 0.78, 2), round(busy * 0.2, 2)
        wait = round(rnd.uniform(0.5, 2.5), 2)
        idle = round(max(0.0, 100 - usr - sys_ - wait), 2)
        runq = round(max(0.5, runq_peak * load + rnd.uniform(-1, 1)), 2)
        pg = round(min(99, pgsp * (0.7 + 0.3 * load)), 2)
        po = round(pageout * load * 300, 2)
        cm = round(min(99, comp * (0.92 + 0.08 * load)), 2)
        out += [
            f"ZZZZ,{t},{i // 12:02d}:{i % 12 * 5:02d}:00,{day:%d-%b-%Y},,",
            f"CPU_ALL,{t},{usr},{sys_},{wait},{idle},{lcpu}.00,",
            (f"LPAR,{t},{physc:.2f},{vp}.00,{lcpu}.00,16.00,{ent:.2f},128.00,"
             f"{max(0.5, 6 - 4 * load):.2f},0.00,0.00,1.00,"),
            (f"MEMREAL,{t},4194304.00,{int(400000 * (1 - load * 0.5))}.00,18.00,{cm},"
             f"{max(1, 95 - cm):.2f},5.00,"),
            f"MEMVIRT,{t},1048576.00,{100 - pg:.2f},{pg},1.00,1.00,{po / 4:.2f},{po},0,0,0,",
            (f"PROC,{t},{runq},0.00,4000.00,20000.00,10.00,10.00,1.00,1.00,{runq / 2:.2f},"
             "0.00,450.00,"),
            f"DISKBUSY,{t}," + ",".join(f"{min(99, b * load + rnd.uniform(0, 3)):.2f}"
                                       for _, b in disks) + ",",
        ]
        if lan:
            kb = [max(0.1, k * load * rnd.uniform(0.85, 1.0)) for _, k, _ in lan]
            out.append(f"LAN,{t}," + ",".join(f"{k * 0.4:.2f}" for k in kb) + ","
                       + ",".join(f"{k * 0.6:.2f}" for k in kb) + ","
                       + ",".join(f"{(dp * load if load > 0.6 else 0):.2f}" for _, _, dp in lan) + ",")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- HMC (EXPERIMENTAL, synthetic)

def hmc_run(at: datetime) -> str:
    """One synthetic HMC collection in the .hk layout of aix_mcp.hmc ([ASSUMED] until tested on
    a real HMC). SRCs are synthetic (SYN) on purpose: they are not real IBM reference codes."""
    d = lambda h: (at - timedelta(hours=h)).strftime("%m/%d/%Y %H:%M:%S")  # noqa: E731
    lines = [f"H|hmc|hmc-01", f"H|collected_at|{ts(at)}", "H|hmc_version|V10R3 M1060 (synthetic)",
             "H|collector|aix-mcp hmc (synthetic)", "H|version|0.1"]
    for c, cmd in (("frames", "lssyscfg -r sys -F name,type_model,serial_num,state"),
                   ("firmware", "lslic -m <sys> -t sys"), ("lpars", "lssyscfg -r lpar -m <sys>"),
                   ("proc_mem", "lshwres -r proc|mem -m <sys> --level lpar"),
                   ("events", "lssvcevents -t hardware -d 7"), ("refcodes", "lsrefcode -r lpar -m <sys>")):
        lines.append(f"C|{c}|OK|0.800|0|-|{cmd}")
    lines += [
        "S|SYN0001|9105-42A|SYN0001|Operating|FW1060.51|FW1060.51|FW1060.51",
        # SYN0002 activated FW1060.60 but has not accepted it (host-03's lsmcode shows the same)
        "S|SYN0002|9105-42A|SYN0002|Operating|FW1060.60|FW1060.60|FW1060.51",
        "R|SYN0001|vios-01|1|vioserver|Running|VIOS 4.1.0.10|default|shared|1.0|2|8192",
        "R|SYN0001|vios-02|2|vioserver|Running|VIOS 4.1.0.00|default|shared|1.0|2|8192",
        "R|SYN0001|host-01|5|aixlinux|Running|AIX 7.3 7300-04-01-2546|normal|shared|1.0|4|16384",
        "R|SYN0001|host-02|6|aixlinux|Running|AIX 7.3 7300-04-01-2546|normal|shared|1.0|2|16384",
        # host-07 is shut down: that is why vios-01 vfchost2 is NOT_LOGGED_IN
        "R|SYN0001|host-07|7|aixlinux|Not Activated|AIX 7.2 7200-05-09-2446|normal|shared|0.5|2|8192",
        # host-08 runs but has no aix-mcp collector yet: a coverage gap
        "R|SYN0001|host-08|8|aixlinux|Running|AIX 7.3 7300-03-02-2520|normal|shared|0.5|2|8192",
        "R|SYN0002|host-03|3|aixlinux|Running|AIX 7.3 7300-02-02-2420|normal|shared|2.0|4|16384",
        f"W|0000100231|SYN0001|B7SYN012|Open|{d(30)}|{d(2)}|PCIe adapter port reported link errors"
        "|FC adapter, slot P1-C2 (vios-01 fcs1)|vios-01",
        f"W|0000100235|SYN0002|11SYN002|Open|{d(14)}|{d(14)}|Power supply redundancy lost|Power supply E1|-",
        f"W|0000100198|SYN0002|B1SYN003|Closed|{d(120)}|{d(118)}|Service processor reset and recovered|-|-",
        f"Z|SYN0001|host-07|00000000|{d(26)}",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the estate

def build(out: Path, days: int, now: datetime) -> list[Path]:
    written = []
    fw_a = (FW_A, FW_A, "temporary")

    def put(host, at, text):
        sub = out / host if at == now_run else out / host / "history"
        sub.mkdir(parents=True, exist_ok=True)
        p = sub / f"{host}_storage_{ts(at)}.kh"
        p.write_text(text, encoding="utf-8", newline="\n")
        written.append(p)

    now_run = now.replace(minute=15, second=0, microsecond=0) - timedelta(hours=1)
    runs = [now_run - timedelta(days=d) for d in range(days - 1, -1, -1)]

    for i, at in enumerate(runs):
        last = at == now_run
        # host-01: moved frames and was updated overnight before today's run
        put("host-01", at, client_lpar(
            "host-01", at, oslevel="7300-04-01-2546" if last else "7300-03-02-2520",
            part=5, serial="02SYN0001" if last else "02SYN0002",
            fw=fw_a if last else (FW_B_PERM, FW_B_TEMP, "temporary")
            if i >= len(runs) - 3 else (FW_B_PERM, FW_B_PERM, "permanent"),
            fs=[("/", "hd4", 2048, 36), ("/usr", "hd2", 6144, 81),
                ("/data01", "fslv00", 102400 if last else 81920, 97 if last else 95)],
            disks=[("hdisk0", "rootvg", "00aa000000000101", 51200, False, False,
                    "no_reserve", 60),
                   ("hdisk1", "datavg", "00aa000000000102", 102400 if last else 51200,
                    last, False, "no_reserve", 60),
                   ("hdisk2", "appvg(concurrent)", "00aa000000000103", 51200, False, True,
                    "single_path", 0)],
            fc={"part": 5, "wwpn": "0001"}, scsi_down=("fscsi1",) if last else (),
            hung="hdisk2" if last else None, fc_recov={"fcs1": ("delayed_fail", "no")},
            ents=[("ent0", VETH, "LAN_OPERATIONAL", "-", 0, 0, 0, 0, 0, 0, 0, 0, 100, "-",
                   "1 days 0 hours"),
                  ("ent1", VETH, "LAN_OPERATIONAL", "-", 0, 0, 0, 44394 if last else 41870,
                   0, 5200 if last else 4900, 0, 44394 if last else 41870, 300, "-",
                   "1 days 0 hours")],
            ifs=[("en0", 1500, "10.20.0.5", 21000000, 0, 19000000, 0, 0),
                 ("en1", 9000, "10.30.0.5", 88000000, 0, 120000000, 0, 0)]))
        # host-02: storage healthy; the story is in the performance data
        put("host-02", at, client_lpar(
            "host-02", at, oslevel="7300-04-01-2546", part=6, serial="02SYN0001", fw=fw_a,
            fs=[("/", "hd4", 2048, 41), ("/usr", "hd2", 6144, 78),
                ("/app", "fslv01", 204800, 64)],
            disks=[("hdisk0", "rootvg", "00aa000000000201", 51200, False, False,
                    "no_reserve", 60),
                   ("hdisk1", "appvg", "00aa000000000202", 204800, False, False,
                    "no_reserve", 60)],
            fc={"part": 6, "wwpn": "0002"}))
        # host-03: older TL, firmware not accepted, /oracle full, disk added today
        disks3 = [("hdisk0", "rootvg", "00aa000000000301", 51200, False, False,
                   "no_reserve", 60),
                  ("hdisk1", "oravg", "00aa000000000302", 256000, False, False,
                   "no_reserve", 60),
                  ("hdisk2", "oravg", "00aa000000000303", 256000, False, False,
                   "no_reserve", 60)]
        if last:
            disks3.append(("hdisk3", "None", "none", 256000, False, False, "no_reserve", 60))
        put("host-03", at, client_lpar(
            "host-03", at, oslevel="7300-02-02-2420", part=3, serial="02SYN0002",
            fw=(FW_B_PERM, FW_B_TEMP, "temporary") if i >= len(runs) - 3
            else (FW_B_PERM, FW_B_PERM, "permanent"),
            fs=[("/", "hd4", 2048, 52), ("/usr", "hd2", 6144, 88),
                ("/tmp", "hd3", 4096, 93 if last else 71),
                ("/oracle", "fslv02", 491520, min(99, 93 + i))],
            disks=disks3, fc={"part": 3, "wwpn": "0003"}))
        # VIOS pair on frame SYN0001
        put("vios-01", at, vios(
            "vios-01", at, part=1, ioslevel="4.1.0.10", fw=fw_a,
            maps=[("vfchost0", 30, "5", "host-01", "LOGGED_IN", "fcs0"),
                  ("vfchost1", 31, "6", "host-02", "LOGGED_IN", "fcs0"),
                  ("vfchost2", 32, "7", "host-07",
                   "NOT_LOGGED_IN" if last else "LOGGED_IN", "fcs1")],
            ports=[("fcs0", 1), ("fcs1", 0)], crc=9))
        put("vios-02", at, vios(
            "vios-02", at, part=2, ioslevel="4.1.0.00", fw=fw_a,
            maps=[("vfchost0", 30, "5", "host-01", "LOGGED_IN", "fcs1"),
                  ("vfchost1", 31, "6", "host-02", "LOGGED_IN", "fcs1")],
            ports=[("fcs0", 1), ("fcs1", 1)], sea_state="BACKUP"))

    # daily performance recordings, one file per host per day
    perf = {
        "host-01": lambda d: dict(ent=1.0, vp=4, lcpu=16, base=0.2, peak=1.4, runq_peak=6,  # noqa: C408
                                  comp=62, pgsp=8, pageout=0, disks=[("hdisk0", 8),
                                  ("hdisk1", 45), ("hdisk2", 20)],
                                  # ent1 (backup VLAN) drops received frames at busy hours
                                  lan=[("ent0", 2400, 0), ("ent1", 9000, 1.5)]),
        "host-02": lambda d: dict(ent=0.75 if d >= 2 else 1.0, vp=2, lcpu=8, base=0.4,  # noqa: C408
                                  peak=2.0, runq_peak=30, comp=70, pgsp=12, pageout=0,
                                  disks=[("hdisk0", 6), ("hdisk1", 55)],
                                  lan=[("ent0", 38000, 0)]),
        "host-03": lambda d: dict(ent=2.0, vp=4, lcpu=16, base=0.5, peak=1.6, runq_peak=8,  # noqa: C408
                                  comp=93, pgsp=60 + 2 * (days - d), pageout=0.08,
                                  disks=[("hdisk0", 10), ("hdisk1", 82), ("hdisk2", 76)],
                                  lan=[("ent0", 1200, 0)]),
    }
    for host, spec in perf.items():
        pdir = out / host / "perf"
        pdir.mkdir(parents=True, exist_ok=True)
        for d in range(days - 1, -1, -1):
            day = (now - timedelta(days=d)).replace(hour=0, minute=0, second=0,
                                                   microsecond=0)
            if d == 0:   # today's recording is still running: yesterday is the newest
                continue
            p = pdir / f"{host}_{day:%y%m%d}.nmon.csv"
            p.write_text(nmon_day(host, day, seed=sum(map(ord, host)) * 100 + d, **spec(d)),
                         encoding="utf-8", newline="\n")
            written.append(p)
    hdir = out / "hmc-01"
    hdir.mkdir(parents=True, exist_ok=True)
    for old in hdir.glob("hmc-01_hmc_*.hk"):
        old.unlink()
    hp = hdir / f"hmc-01_hmc_{ts(now_run)}.hk"
    hp.write_text(hmc_run(now_run), encoding="utf-8", newline="\n")
    written.append(hp)
    return written


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("out", help="evidence folder to write (synthetic hosts are replaced)")
    ap.add_argument("--days", type=int, default=7, help="days of history (default 7)")
    a = ap.parse_args()
    out = Path(a.out)
    for h in HOSTS:
        if (out / h).is_dir():
            shutil.rmtree(out / h)
    files = build(out, max(2, a.days), datetime.now(timezone.utc))
    print(f"wrote {len(files)} files for {len(HOSTS)} synthetic hosts under {out}")


if __name__ == "__main__":
    main()
