# VIOS read-only commands (run as padmin)

Paraphrased from SG24-7590 (VIOS storage and network monitoring), SG24-7940 (VIOS
configuration), SG24-8062 (best practices). The `padmin` restricted shell uses ioscli syntax.

## NPIV

| Command | Read |
|---|---|
| `lsnports` | `name physloc fabric tports aports swwpns awwpns` (SG24-7940 p.519). `fabric=1` means NPIV-ready. `tports`/`aports` = total/available NPIV ports; `swwpns`/`awwpns` = total/available target WWPNs (IBM docs) |
| `lsmap -npiv -all` | Per vfchost: `Name`, `Physloc` (slot), `ClntID`, `ClntName`, `ClntOS`, `Status`, `FC name` (backing fcs), `FC loc code`, `Ports logged in`, `Flags`, `VFC client name`, `VFC client DRC` (SG24-7590 p.294) |
| `lsmap -npiv -vadapter vfchostN` | One vfchost (SG24-7940 p.519) |
| `lsdev -dev vfchost*`, `lsdev -dev fcs*` | Device state (SG24-7940 p.518) |

Healthy: `Status:LOGGED_IN`, ports logged in ≥ 1, FC name and VFC client name filled in
(SG24-7590 p.294). Problem: `NOT_LOGGED_IN` with ports logged in 0, `Flags:4<NOT_LOGGED>` and an
empty client name (SG24-7590 p.294-295). Possible causes (IBM docs): the client is not active,
or its adapter is missing from the profile; no fcs mapped (FC name empty); the physical port is
not NPIV-ready or its link is down. A zoning error more often shows `LOGGED_IN` with no LUNs on
the client *(verify)*. For Live Partition Mobility both WWPNs of each client adapter must be
zoned (SG24-7940 p.521).

## vSCSI and VIOS disks

| Command | Read |
|---|---|
| `lsmap -all` | Per vhost (`SVSA`): slot, Client Partition ID (hex), and per VTD: `Status`, `LUN`, `Backing device` (SG24-7590 p.294) |
| `lsmap -vadapter vhostN` | One vhost (SG24-7590 p.308) |
| `lsdev -type disk` | All expected disks Available (SG24-7590 p.309) |
| `lspath` | VIOS's own disk paths all Enabled (SG24-7590 p.309) |
| `lsdev -dev hdiskN -attr` | `reserve_policy`, `hcheck_interval`, `algorithm`, `queue_depth` (SG24-7940 p.542) |
| `chkdev -dev hdiskN -verbose` | Disk identity (`UDID`, `IDENTIFIER`, `PVID`) to compare across the VIOS pair (SG24-7940 p.215) |
| `lsvg rootvg`, `lsvg -pv rootvg` | VIOS rootvg: no stale PPs, no missing disks (SG24-7590 p.309) |
| `bootlist -mode normal -ls` | Both rootvg mirror disks listed (SG24-7940 p.460). Only `-ls` reads: `bootlist -mode normal <disks>` **sets** the boot list |
| `errlog`, `errlog -ls` | VIOS error log, summary / detail (SG24-7590 p.448-449). Never `errlog -rm`: it deletes entries (`-rm 0` deletes all) |
| `viostat -extdisk` | Per disk: `timeouts`, `fails`, `avgserv`, `avgwqsz`, `sqfull` (SG24-7590 p.311) |
| `fcstat fcsN` | Adapter resource counters (0 = no resource shortage) and link counters (SG24-8062 p.119). Never `fcstat -z`: it resets the statistics |
| `ioslevel` | VIOS level (SG24-7590 p.391) |

`viostat -extdisk` fields are rates per second, as in `iostat -D` (IBM docs). `timeouts` or `fails`
above 0 = path or storage errors (**high**). `sqfull` (times per second the service queue was
full) above 0 with a growing `avgwqsz` = queue depth reached (**medium**). Do not keep detailed
viostat running long-term (SG24-8062 p.116).

## Shared Ethernet Adapter

| Command | Read |
|---|---|
| `lsmap -all -net` | SEA, its virtual and physical adapters (SG24-7590 p.417) |
| `lsdev -dev entN -attr` | On the SEA device: `ha_mode`, `ctl_chan`, `real_adapter`, `virt_adapters`, `pvid`, `thread`, `accounting` (SG24-7590 p.251-252) |
| `entstat -all entN \| grep -i priority` | `Priority` and `Active` (SG24-8062 p.118) |
| `entstat -all entN` | Full: `State` (e.g. `PRIMARY`, `PRIMARY_SH` in load sharing), times became primary/backup, control channel (SG24-7940 p.636-637) |

Never `entstat -reset`: it resets all adapter statistics, including the became-primary/backup
counters (SG24-7590 p.242).

Reading it:
- `ha_mode=auto`: primary `Priority: 1 Active: True`, backup `Priority: 2 Active: False`
  (SG24-7940 p.631).
- `ha_mode=sharing` (State `PRIMARY_SH`): each VIOS has some trunk adapters `Active: True` and
  others `Active: False`. Every VLAN must be active on exactly one VIOS (SG24-7940 p.633, p.637).
- `ctl_chan` may be empty on VIOS 2.2.3.0 and later: the partners find each other by PVID over
  VLAN 4095 (IBM docs). Not a finding by itself.

`seastat -d entN` only works if SEA accounting is already enabled; enabling it is a change
(SG24-7590 p.251). Never `seastat -c` (clears statistics) and never `chdev ... ha_mode=standby`
(that is a manual failover, SG24-7940 p.631).

## Client side of network redundancy (AIX LPAR, root)

`entstat -d entN | grep Active` on an EtherChannel/NIB device: healthy shows the primary
channel. Backup channel active while both VIOS are up = **medium** (a virtual adapter's link is
always up, so NIB does not fail back by itself; SG24-7590 p.239). Never `entstat -r` (resets the
statistics) and never `/usr/lib/methods/ethchan_config -f` (forces NIB back to the primary
channel: a change for a senior administrator).

## Not for routine checks

`oem_setup_env` (root shell; needed for `pcmpath`, `mpio_get_config`, `manage_disk_drivers`;
SG24-7590 p.301, SG24-8062 p.86): Senior administrator only, and only when the storage vendor or
IBM support asks (SG24-7940 p.454 keeps it for supported third-party storage configuration).
