"""Network records (entstat -d, netstat -in) and their findings."""

from aix_mcp.findings import network_findings
from aix_mcp.records import parse_text

KH = """H|host|h7
H|collected_at|20261206T120000Z
E|ent0|Virtual I/O Ethernet Adapter (l-lan)|LAN_OPERATIONAL|-|0|0|0|0|0|0|0|0|2086|-|14 days 23 hours
E|ent1|2-Port 10 Gigabit Ethernet PCI-Express Adapter|Up|10000 Mbps Full Duplex|0|12|0|340|9|5200|0|0|-|-|3 days 2 hours
E|ent2|4-Port Gigabit Ethernet PCI-Express Adapter|Down|-|0|0|0|0|0|0|0|0|-|-|3 days 2 hours
E|ent3|Virtual I/O Ethernet Adapter (l-lan)|LAN_OPERATIONAL|-|0|0|0|0|0|0|4|7|1|-|3 days 2 hours
E|ent4|4-Port Gigabit Ethernet PCI-Express Adapter|Up|1000 Mbps Half Duplex|0|0|0|0|0|0|0|0|-|-|3 days 2 hours
I|en0|9000|10.20.0.9|1437027|0|1141291|0|0
I|en1|1500|10.1.1.5|5000|3|4000|0|0
I|lo0|16896|127.0.0.1 ::1%1|355437|1|355437|0|0
"""


def test_records_parse_with_numbers():
    col = parse_text(KH)
    e = {r["adapter"]: r for r in col.get("E")}
    assert e["ent0"]["link"] == "LAN_OPERATIONAL" and e["ent0"]["pvid"] == 2086
    assert e["ent1"]["rx_errors"] == 12 and e["ent1"]["no_resource"] == 5200
    assert e["ent1"]["speed"] == "10000 Mbps Full Duplex" and e["ent1"]["sea_state"] is None
    i = {r["interface"]: r for r in col.get("I")}
    assert i["en0"]["mtu"] == 9000 and i["lo0"]["addresses"] == "127.0.0.1 ::1%1"


def test_network_findings():
    got = {(f["id"], f["subject"]) for f in network_findings(parse_text(KH))}
    assert got == {
        ("net_crc_errors", "ent1"), ("net_adapter_errors", "ent1"), ("net_no_resource", "ent1"),
        ("net_link_down", "ent2"), ("net_hypervisor_failures", "ent3"),
        ("net_half_duplex", "ent4"), ("net_interface_errors", "en1"),
    }  # healthy ent0 and en0 raise nothing; lo0 errors are ignored


def test_no_network_records_no_findings():
    assert network_findings(parse_text("H|host|h8\nH|collected_at|20261206T120000Z\n")) == []
