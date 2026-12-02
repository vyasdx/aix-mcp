# Read-only commands for a human (storage paths)

Use when aix-mcp evidence is old, a check is missing, or a senior administrator wants live detail. AIX as root;
VIOS as `padmin`. Ask for the output and read it with [attributes.md](attributes.md).

## AIX client

| Command | Read |
|---|---|
| `lspath` | Every line should be `Enabled hdiskN <parent>` |
| `lspath \| grep -v Enabled` | Only the problem paths |
| `lspath -l hdiskN` | Paths of one disk |
| `lspath -AHE -l hdiskN -p <parent> -w <connection>` | Path `priority` (1 is highest). `-w` is needed when several paths share one parent (normal with NPIV); get it from `lspath -l hdiskN -F parent:connection` |
| `lsmpio -l hdiskN` | `status` and `path_status` per path (AIX PCM). Codes combine, e.g. `Sel,Opt` |
| `lsmpio -are` | Per FC adapter: WWPN, `Link State`, remote ports, connection errors (10 min / 60 min / 24 h). Virtual FC may say "PCM does not report connection errors" |
| `lsmpio -af` | Fabric congestion (fpin) counts per adapter (IBM docs, `lsmpio` command; not yet lab-run) |
| `lsmpio -Sd -l hdiskN` | Per-path counters: timeouts, transport errors, path failure count (SG24-8453 p.49). `-d` only works with `-S` (IBM docs) |
| `lsattr -El hdiskN` | `hcheck_interval`, `hcheck_mode`, `algorithm`, `reserve_policy`, `queue_depth`, `max_transfer` |
| `lsattr -El fscsiN` | `fc_err_recov`, `dyntrk`, `attach` |
| `lsattr -El fcsN` | `num_cmd_elems`, `max_xfer_size` |
| `lsattr -El vscsiN` | `vscsi_err_recov`, `vscsi_path_to` |
| `lscfg -vl vscsiN` / `lscfg -vl fcsN` | Location code (slot `C<n>`), WWPN |
| `fcstat fcsN` | Resource counters and link counters (see below). Works on AIX LPARs too (SG24-7590 p.470). Never add `-z` (resets statistics) or `-d` (opens the adapter in diagnostic mode) |
| `lsdev -Cc disk`, `lsdev -Cc adapter` | Available vs Defined |
| `errpt \| head -50` | Path and disk errors around the time of the alert |

**Do not use** `lsmpio -o` (sends I/O down every path, including failed ones; can take minutes;
SG24-8453 p.47), `lsmpio -z` (resets statistics) or `lsmpio -q` (SCSI queries to the device;
senior administrator only). Flag meanings: IBM docs, `lsmpio` command.

## fcstat counters

- `No DMA Resource Count`, `No Adapter Elements Count`, `No Command Resource Count`: 0 is
  healthy. Non-zero means I/O queued at the adapter for lack of resources (points at
  `max_xfer_size` or `num_cmd_elems`) (SG24-8062 p.88, p.119). Counters run since boot or
  the last statistics reset: compare two samples.
- `Link Failure Count`, `Loss of Sync Count`, `Invalid CRC Count` growing between samples
  suggest cabling, optics or switch-port trouble *(interpretation is field practice)*. On a
  **virtual** FC client adapter these show `-1` or 0 (not reported; `-1` seen in the lab): read
  them on the VIOS instead.
- Never use `fcstat -z` (resets statistics) or `fcstat -d` (diagnostic open) (IBM docs, `fcstat` command).

## Third-party multipath (only if installed)

| Driver | Command (root; on VIOS via `oem_setup_env`, which is senior administrator only) | Healthy |
|---|---|---|
| SDDPCM | `pcmpath query device`, `pcmpath query adapter` | Device paths: State `OPEN`, Mode `NORMAL`, Errors 0 (REDP-5254 p.59). Adapters: State `NORMAL`, Mode `ACTIVE` (SG24-8062 p.89). `*` marks non-preferred paths *(verify)* |
| PowerPath | `powermt display dev=all`, `powermt display paths` | All paths alive *(verify)* |
| HDLM | `dlnkmgr view -path` | All paths Online *(verify)* |
| Veritas DMP | `vxdmpadm getsubpaths`, `vxdmpadm listctlr all` | All ENABLED *(verify)* |
| Any | `manage_disk_drivers -l` | Which driver claims which storage family (SG24-8062 p.86) |

**Do not use** the state-changing forms of these tools: `pcmpath set ...`, `powermt restore`,
`powermt config`, `powermt set`, `powermt remove`, `dlnkmgr online`, `dlnkmgr offline`,
`vxdmpadm enable`, `vxdmpadm disable`, or `manage_disk_drivers -d ... -o ...` (changes the
driver; needs a reboot). Only the `query`, `display`, `view`, `get`, `list` and `-l` forms are
read-only.

## Before a planned VIOS reboot (SG24-7590 p.424-426)

On every client of that VIOS: `lspath` all Enabled; `lsattr -El hdiskN` shows
`hcheck_interval` 60; `lsvg rootvg` shows no stale PPs and quorum off for client mirrors;
`lsvg -p rootvg` nothing missing; NIB `entstat -d entN | grep Active` on the primary channel
(SG24-7590 p.238).
Any gap: do not proceed; hand to a senior administrator.
