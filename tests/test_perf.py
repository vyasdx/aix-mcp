from pathlib import Path

from aix_mcp.perf import parse_nmon, parse_nmon_file, perf_findings, summarise

DATA = Path(__file__).parent / "data"
DAY = DATA / "host-01" / "perf" / "host-01_261120.nmon.csv"


def test_parse_file_and_times():
    day = parse_nmon_file(DAY)
    assert day.host == "host-01" and day.date == "2026-11-20"
    assert day.snapshots == 24 and day.interval_s == 300
    assert day.times[0] == "08:00" and day.times[-1] == "09:55"
    assert set(day.disk_busy) == {"hdisk0", "hdisk1"}  # cd0 is not an hdisk


def test_summary_numbers():
    s = summarise(parse_nmon_file(DAY))
    assert s["entitled"] == 0.5 and s["virtual_cpus"] == 2.0 and s["logical_cpus"] == 8.0
    assert s["physc"]["max"] == 1.95 and s["physc"]["p95"] == 1.95
    assert s["pct_time_over_entitlement"] == 75.0          # 18 of 24 snapshots
    assert s["memory_mb"] == 4096
    assert s["busiest_disks"][0]["disk"] == "hdisk1"
    assert s["physc_peak_hour"] == "09"


def test_findings_from_summary():
    ids = {f["id"] for f in perf_findings(summarise(parse_nmon_file(DAY)))}
    assert ids == {"perf_vcpu_ceiling", "perf_over_entitlement", "perf_run_queue",
                   "perf_paging_space_io", "perf_computational_memory",
                   "perf_paging_space_used", "perf_disk_busy"}


def test_missing_sections_are_tolerated():
    day = parse_nmon("AAA,host,h1,\nZZZZ,T0001,00:00:00,01-Jan-2026,\n")
    s = summarise(day)
    assert s["physc"] is None and s["busiest_disks"] == [] and perf_findings(s) == []


LAN_DAY = """AAA,host,h9,
AAA,interval,300,
LAN,LAN Interfaces Statistics,ent0/kbytesout,ent1/kbytesout,ent0/kbytesin,ent1/kbytesin,ent0/recvdrops,ent1/recvdrops,
ZZZZ,T0001,10:00:00,02-Dec-2026,
ZZZZ,T0002,10:05:00,02-Dec-2026,
ZZZZ,T0003,10:10:00,02-Dec-2026,
LAN,T0001,100.0,1.0,300.0,2.0,0.00,0.00,
LAN,T0002,120.0,1.0,280.0,2.0,0.50,0.00,
LAN,T0003,500.0,1.0,900.0,2.0,0.10,0.00,
"""


def test_lan_adapters_and_drops():
    s = summarise(parse_nmon(LAN_DAY))
    top = s["busiest_adapters"][0]
    assert top["adapter"] == "ent0" and s["busiest_adapters"][1]["adapter"] == "ent1"
    assert top["kb_total_per_s"]["max"] == 1400.0 and top["kb_in_per_s"]["max"] == 900.0
    assert top["recv_drops_day"] == 180                   # (0 + 0.5 + 0.1) per s x 300 s
    assert s["busiest_adapters"][1]["recv_drops_day"] == 0
    f = [x for x in perf_findings(s) if x["id"] == "perf_net_recv_drops"]
    assert len(f) == 1 and f[0]["subject"] == "ent0" and f[0]["severity"] == "low"


def test_no_lan_section_means_no_adapters():
    assert summarise(parse_nmon_file(DAY))["busiest_adapters"] == []
