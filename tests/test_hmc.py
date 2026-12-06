"""HMC evidence (experimental): parsing, findings and the join to AIX hosts."""

from aix_mcp.hmc import aix_join, hmc_findings, parse_hmc_text

HK = """H|hmc|hmc-x
H|collected_at|20261206T111500Z
C|frames|OK|0.8|0|-|lssyscfg -r sys
S|FRA0001|9105-42A|FRA0001|Operating|FW1060.51|FW1060.51|FW1060.51
S|FRA0002|9105-42A|FRA0002|Error|FW1060.60|FW1060.60|FW1060.51
R|FRA0001|lp-a|5|aixlinux|Running|AIX 7.3|normal|shared|1.0|4|16384
R|FRA0001|lp-b|7|aixlinux|Not Activated|AIX 7.2|normal|shared|0.5|2|8192
R|FRA0002|lp-c|3|aixlinux|Error|AIX 7.3|normal|shared|2.0|4|16384
W|1001|FRA0001|B7TEST01|Open|12/05/2026 10:00:00|12/06/2026 09:00:00|adapter link errors|FC adapter|vio-a
W|1002|FRA0002|B1TEST02|Closed|12/01/2026 10:00:00|12/01/2026 11:00:00|recovered|-|-
"""


def test_parse_types():
    c = parse_hmc_text(HK)
    assert c.hmc == "hmc-x" and c.collected_at == "20261206T111500Z"
    r = c.get("R")[0]
    assert r["lpar_id"] == 5 and r["entitled"] == 1.0 and r["mem_mb"] == 16384
    assert c.get("W")[0]["status"] == "Open" and c.get("W")[1]["fru"] is None


def test_findings():
    got = {(f["id"], f["frame"]) for f in hmc_findings(parse_hmc_text(HK))}
    assert got == {("hmc_frame_state", "FRA0002"), ("hmc_firmware_not_accepted", "FRA0002"),
                   ("hmc_firmware_behind", "FRA0001"), ("hmc_open_serviceable_event", "FRA0001"),
                   ("hmc_lpar_state", "FRA0002")}   # Not Activated is a normal state; Closed events are not findings


def test_join_on_serial_and_partition_id():
    frames = parse_hmc_text(HK).get("S")
    idents = [{"host": "a1", "machine_serial": "02FRA0001", "partition_id": 5},
              {"host": "c1", "machine_serial": "02FRA0002", "partition_id": 3},
              {"host": "x1", "machine_serial": "02OTHER99", "partition_id": 5}]
    assert aix_join(frames, idents) == {("FRA0001", 5): "a1", ("FRA0002", 3): "c1"}
