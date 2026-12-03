---
name: aix-vios-check
description: Read-only check of an IBM Virtual I/O Server (VIOS) and the client LPARs it serves, using aix-mcp evidence. Use for NPIV vfchost login state, physical FC port fabric readiness, vSCSI mappings, "which VIOS serves this LPAR's disks", dual-VIOS redundancy, SEA failover state, pre/post VIOS maintenance checks, and "can this VIOS be patched or rebooted" (a go/no-go readiness check). Correlates a client LPAR to its VIOS adapters and physical FC ports, and with an HMC MCP server when one is available.
---

# VIOS check (read-only)

## Ground rules

Read-only. On a VIOS never suggest `chdev -dev`, `mkvdev`, `rmvdev`, `vfcmap`, `cfgdev`,
`mirrorios`, `seastat -c`, `errlog -rm`, `entstat -reset`, `fcstat -z`, `bootlist -mode normal <disks>`,
backups, or `oem_setup_env` (it gives a root shell; senior administrator only). See the
never-run list in **aix-health-check**. State `evidence_age_hours`. If the problem started after `collected_at`, the evidence predates it: say so, never call it healthy, and ask for `aix-mcp collect <host>` (rule 4 in **aix-health-check**). Commands for a human come
only from [references/vios-commands.md](references/vios-commands.md) and run as `padmin`.

## Step 1: is it a VIOS, and what does it serve?

1. `aix_list_hosts`: the role column says VIOS or LPAR.
2. `aix_host_storage(host=<vios>, sections=["npiv_maps","npiv_ports","vscsi_maps","adapters","fc_links","target_ports"])`.
   NPIV rows carry `vfchost`, `client_id`, `client_name`, `status`, `fc` (backing port) and
   `ports`; vSCSI rows carry `vhost`, `client_id`, `vtd`, `status` and `backing`.
3. `aix_findings(host=<vios>)`: look for `vfchost_not_logged_in`, `npiv_port_no_fabric`,
   `fc_link_not_up`, `path_not_enabled` (the VIOS's own disks) and `filesystem_used`.

## Step 2: read the NPIV and vSCSI picture

| Evidence | Healthy | Problem and severity |
|---|---|---|
| NPIV map status (`lsmap -npiv`) | `LOGGED_IN`, ports logged in ≥ 1, backing `fcs` and client name filled in (SG24-7590 p.294) | `NOT_LOGGED_IN` for a **running** client: that client lost a path through this VIOS (**high**; **page now** if it is the client's only VIOS path). A shut-down or spare client is expected: login starts only when the client is active (IBM docs). |
| Physical port (`lsnports`) | `fabric=1` (SG24-7940 p.519) | `fabric=0`: adapter or switch port not NPIV-ready (**high** if vfchosts are mapped to it) |
| vSCSI map (`lsmap -all`) | Each VTD `Available` with a backing device (SG24-7590 p.294) | VTD not Available (**high**); no VTD on a vhost for an active client |
| FC link | `Up` | Not Up (**high** if clients depend on that port) |

Design checks worth reporting (**low** to **medium**, from SG24-8062 and SG24-7940):
- each client has one virtual FC adapter through **each** VIOS (SG24-8062 p.110);
- one client's vfchosts are not all on the same physical `fcs` (single point of failure, SG24-7940 p.229);
- disks presented by both VIOS use `reserve_policy=no_reserve` on both (SG24-7940 p.535). SSP
  disks are handled by CAA, and some vendor drivers name the attribute differently (SG24-8062 p.98);
- boot (rootvg) and data disks are not mapped on the same vhost, and LV, PV and SSP backing are not mixed on one vhost (SG24-8062 p.93);
- client LV backing devices are not in the VIOS rootvg (SG24-7940 p.203).

## Step 3: correlate client ↔ VIOS ↔ physical port

Details and examples: [references/correlation.md](references/correlation.md).
- Use **slot numbers** (the `C<slot>` in location codes) and the client partition id. Never
  match on vhost or vfchost names: they follow discovery order (SG24-8062 p.57).
- Client partition id comes from `aix_lpar_identity(host=<client>)`. Find it as `client_id` in
  the VIOS NPIV or vSCSI maps. NPIV shows it in decimal; vSCSI `lsmap -all` prints it in hex
  (for example `0x00000005` = 5) (SG24-7590 p.294).
- If an **HMC MCP server** is connected, ask it which VIOS and slots serve the client's virtual
  adapters, then confirm the same slots in aix-mcp evidence. Two sources agreeing is the answer;
  disagreement is itself a finding for a senior administrator.

## Step 4: dual-VIOS view

When both VIOS of a pair have evidence, compare them:
- the same clients mapped on both;
- both healthy at the same time (a problem on only one side means redundancy is reduced, not lost);
- the same LUN on both VIOS: hdisk names can differ, so compare LUN id or UDID (`chkdev`, SG24-7940 p.254).

## Step 5: SEA (network), when asked

aix-mcp does not collect SEA state yet. Give the human the SEA commands in
[references/vios-commands.md](references/vios-commands.md). Both SEAs use the same mode:
`ha_mode=auto` on both, or `sharing` on both.
- **Failover (`auto`):** primary VIOS `Priority: 1 Active: True`, backup `Priority: 2 Active: False`
  (SG24-7940 p.631).
- **Load sharing (`sharing`, State `PRIMARY_SH`):** each VIOS has some trunk adapters
  `Active: True` and others `Active: False`. Healthy means every VLAN is active on exactly one
  VIOS. An active backup is normal here (SG24-7940 p.633, p.637).
- `ctl_chan` is set, or empty on VIOS 2.2.3.0 and later, where the partners find each other by
  PVID over VLAN 4095 (IBM docs). An empty `ctl_chan` is not a finding by itself.

**High:** both VIOS active for the same VLANs (loop or broadcast storm risk, SG24-7940 p.629) or
neither active. **Medium:** with `ha_mode=auto`, the backup is active while the primary is up;
in either mode, the become-primary/backup counters keep climbing (SG24-7940 p.636).

## Step 6: escalate

- **Page now:** a running client with no logged-in NPIV path or no available vSCSI path left;
  many clients affected through one VIOS at once; both SEAs active or neither active.
- **VIOS team the same shift:** any `NOT_LOGGED_IN` for a running client, `fabric=0` with
  mappings, VTD not Available, VIOS rootvg stale or missing disks.
- **Planned review:** design findings from Step 2.

## Step 7: can this VIOS be patched or rebooted? (go/no-go)

A VIOS update ends in a reboot. During it, every client must keep running on the **partner**
VIOS. Answer per client, then overall. This is a readiness check only: the update itself is a
change for the VIOS team, never run from here.

1. **Freshness.** A go/no-go needs evidence from today. If `evidence_age_hours` is over 24 for
   the VIOS, its partner or any client, say so and ask for `aix-mcp collect` on them first.
2. **Clients of this VIOS.** From Step 1: every `client_id`/`client_name` in its NPIV and vSCSI
   maps. Find the partner VIOS: the other VIOS on the same frame (`aix_list_hosts`, same
   `machine_serial`) whose maps list the same clients.
3. **Which client adapter goes through which VIOS.** The NPIV row's `vfc_client` and `vfc_drc`
   (the client adapter and its slot `C<n>`) name the client `fcs` served by that VIOS; the client's
   `fcsN` drives `fscsiN`. Match by slot as in Step 3, never by name.
4. **Per client, through the partner only** (`aix_host_storage(host=<client>,
   sections=["paths","disks","target_ports"])` and `aix_path_health(host=<client>)`):
   - every disk has at least one `Enabled` path on an `fscsi` that goes through the **partner**;
   - the partner-side `fscsi` link is `Up` and its NPIV map on the partner is `LOGGED_IN`;
   - `hcheck_interval` is not 0, so paths through this VIOS come back by themselves afterwards;
   - vSCSI clients: the same disk is mapped from the partner too (Step 4).
   A disk whose only Enabled path goes through this VIOS is a **no-go**: the reboot is an outage
   for that client.
5. **The partner itself.** No `fabric=0` port with mappings, no `fc_link_not_up`, no
   `vfchost_not_logged_in` for a running client, rootvg not full (`aix_findings(host=<partner>)`).
6. **Levels.** `ioslevel` and system `firmware` of both VIOS (`aix_list_hosts`). Different levels
   are expected mid-update; say which one is behind. aix-mcp does not know which levels IBM
   supports: the target level is checked with IBM Fix Central by hand.
7. **Not in the evidence, hand to a person** (commands from
   [references/vios-commands.md](references/vios-commands.md) and the pre-maintenance checklist in
   **aix-storage-paths** (manual-checks)): SEA failover state on both VIOS (Step 5), client NIB
   state, client rootvg mirror and quorum, a current `viosbr` backup, and the change window.

**Answer format:**
```
VIOS <name> patch readiness (evidence <age> h): GO | NO-GO | GO WITH CONDITIONS
Partner: <name>, ioslevel <a> vs <b>
Client     Paths left through the partner     Verdict
host-NN    <disks with an Enabled partner path>/<disks>   OK | OUTAGE: <disk> only via <this VIOS>
Blockers:   <what must be fixed first, owner>
Checked by hand before the window: SEA, NIB, rootvg mirrors, viosbr backup, target level
```
Any client marked OUTAGE makes the answer NO-GO. Fix, re-collect, and check again.
