# Path and adapter attributes: what good looks like

Paraphrased from IBM Redbooks SG24-8062 (PowerVM Best Practices, Table 5-2/5-3 and the
Fibre Channel sections), SG24-7940 (multipathing on the AIX client and VIOS) and SG24-8453
(AIX PCM). **Always report the actual value; defaults changed between AIX levels.**

## Disk (hdiskN)

| Attribute | Expected | Why |
|---|---|---|
| `hcheck_interval` | 60 on client and VIOS (SG24-8062 p.101) | 0 disables health checks, so a Failed path stays Failed (SG24-7940 p.551). It should not be lower than the backing disk's `rw_timeout`: a check sent sooner gains nothing (SG24-8062 p.101). vSCSI client disks default to 0 (SG24-7940 p.529); AIX PCM FC disks default to 60 (SG24-8453 p.46). Always read the actual value. |
| `hcheck_mode` | `nonactive` | Checks paths with no active I/O, including failed ones (SG24-7940 p.529) |
| `hcheck_cmd` | `test_unit_rdy` | Use `inquiry` only when reservation locks are in use (SG24-8062 p.101) |
| `algorithm` | vSCSI client disks: `fail_over` (the only mode vSCSI MPIO supports, SG24-8062 p.101). NPIV or physical FC: `round_robin` or `shortest_queue` are common | `fail_over` on a many-path FC disk uses one path only (SG24-8453 p.46; performance, low) |
| `reserve_policy` | `no_reserve` for any disk seen by two VIOS, shared between hosts, or using round_robin/shortest_queue (SG24-8453 p.47) | `single_path` (the AIX PCM default) on such disks blocks the second VIOS or node, or breaks failover |
| `queue_depth`, `max_transfer` | vSCSI client equal to the VIOS backing disk (SG24-8062 p.101) | A client value above the VIOS value causes queuing *(verify)*. Defaults are right in most cases; the storage vendor decides changes (SG24-8062 p.100) |

After a move from SDDPCM to AIX PCM, attributes return to system defaults (queue_depth,
algorithm, reserve_policy). Check them again. SDDPCM is not supported on POWER9
(SG24-8453 p.51) or later systems *(verify)*: a host still on SDDPCM there is a supportability finding.

## FC protocol device (fscsiN)

| Attribute | Expected | Why |
|---|---|---|
| `fc_err_recov` | `fast_fail` with multipath | Fails I/O at once after a link event so MPIO switches paths quickly (SG24-8062 p.88). Default is `delayed_fail` on physical FC ports, on the VIOS or an LPAR with a dedicated adapter (SG24-7940 p.538). Current AIX levels set `fast_fail` by default on virtual FC (NPIV) clients (SG24-8062 p.111). Report the actual value. |
| `dyntrk` | `yes` | Lets the host follow a target's N_Port ID change after SAN re-cabling (SG24-8062 p.88). Always on for virtual FC clients (SG24-8062 p.111). |
| `attach` | `switch` for fabric attach | |

## FC adapter (fcsN)

`num_cmd_elems` and `max_xfer_size`: raise only after analysis, gradually, with the vendor,
and with a reboot (SG24-8062 p.89). On NPIV, client values must not exceed the VIOS physical adapter's values, or
the client may fail to configure devices or fail to boot (SG24-8062 p.112).

## vSCSI client adapter (vscsiN)

| Attribute | Expected (dual VIOS) |
|---|---|
| `vscsi_err_recov` | `fast_fail` (keep `delayed_fail` for a single-path setup) (SG24-8062 p.102) |
| `vscsi_path_to` | 30 (0, the default, disables it; a hung VIOS may then not trigger failover) (SG24-8062 p.102, SG24-7940 p.547) |

## lsmpio `path_status` codes (AIX PCM, SG24-8453 Table 1-1, p.48)

| Code | Meaning | Severity |
|---|---|---|
| `Opt`, `Act` | Optimised / active path | OK |
| `Sel` | Selected for I/O now | OK |
| `Non`, `Pas` | Non-preferred / passive controller | Normal on those paths |
| `Fai` | Path has failed. **status can still read Enabled** | high: the hidden-failure signal |
| `Deg` | Degraded; errors seen, PCM avoiding it | high on in-use disks |
| `Rsv` | Unexpected reservation conflict: another host may be using the disk | high (data risk) |
| `Clo` | Closed | medium if only some paths of an open disk |

## Example: a healthy NPIV disk on AIX 7.3 TL4 (lab)

`algorithm shortest_queue`, `hcheck_interval 60`, `hcheck_mode nonactive`, `hcheck_cmd test_unit_rdy`,
`reserve_policy no_reserve`, `queue_depth 32`, `rw_timeout 30`, `timeout_policy fail_path`; on the
fscsi: `fc_err_recov fast_fail`, `dyntrk yes`, `attach switch`. Eight paths over four virtual FC
adapters, half `Sel,Opt` and half `Non` (preferred and non-preferred storage nodes).

## Path counts

About 4 to 8 paths per LUN. More paths make error recovery, boot and device configuration
slower (SG24-8062 p.112). With dual VIOS, each disk should be reachable through both.
