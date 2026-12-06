---
name: aix-hmc-check
description: Read-only frame and HMC check for system administrators with aix-mcp's experimental HMC tools. Use for "is this frame healthy", open serviceable events and SRCs on a managed system, system firmware installed vs activated vs accepted, which LPARs and VIOS run on a frame (including ones aix-mcp does not collect), why an LPAR or vfchost is down (LPAR not activated), and frame-level checks before maintenance or live partition mobility. Joins HMC data to AIX evidence on frame serial and partition id. Never changes anything on the HMC.
---

# HMC frame check (read-only, EXPERIMENTAL)

The `hmc_*` tools read HMC evidence (`*.hk` files) collected with list-only HMC commands. They
are **experimental**: the record layout is *[ASSUMED]* until tested on a real HMC, and the demo
estate uses synthetic HMC data with made-up SRCs (`…SYN…`). Say so when you answer from them.

If the client has IBM Power Autonomous Operations (PAO) with its HMC MCP server (HMC
11.2.1120.0 or later), prefer PAO's tools for HMC data (for example
`fetch_system_serviceable_events`, `audit_system_firmware`). These tools are a bridge for
estates PAO cannot serve.

## Step 1: frames, firmware and findings

`hmc_frames()` (or `hmc_frames(frame=...)`): model, serial, state and system firmware, plus
findings:

| Finding | Means | What to say |
|---|---|---|
| `hmc_frame_state` (high) | Frame not Operating/Standby (Error, No Connection, …) | Frame-level problem: every LPAR on it is at risk. Hardware or HMC connectivity owner |
| `hmc_open_serviceable_event` (medium) | An open hardware event with an SRC | Give problem number, SRC, first and last reported, FRU and affected LPAR. IBM support decides the fix |
| `hmc_firmware_not_accepted` (low) | Activated level differs from the accepted (permanent) side | An update was activated and not accepted: a rollback is still possible; accept it in a change window |
| `hmc_firmware_behind` (info) | Older than the newest level running in this estate | Inconsistent levels; compare with IBM's recommended level before planning |
| `hmc_lpar_state` (medium) | An LPAR in Error or another abnormal state | Name the LPAR and frame; `Not Activated` alone is normal (shut down) |

Always give the HMC evidence age (`evidence_age_hours`). Old HMC evidence means old events.

## Step 2: open serviceable events

`hmc_serviceable_events(frame=..., status="open")`. Use `status="all"` to see recently closed
events (last 7 days): a closed event that matches today's AIX symptom is still useful history.
Never suggest opening, closing or calling home an event from these tools.

## Step 3: join to the AIX view

`hmc_lpars(frame=...)` lists every LPAR and VIOS on the frame with `aix_host`, the aix-mcp host
matched on frame serial + partition id.

- `aix_host` empty and state `Running`: the LPAR has **no aix-mcp collector** (coverage gap).
  Say its OS-level health is unknown.
- `aix_host` empty and state `Not Activated`: shut down. This explains a VIOS `vfchost` that is
  NOT_LOGGED_IN for that client: check `aix_findings(host=<vios>)` and say so.
- For matched hosts, correlate an open event with the OS evidence: an FC adapter event on a
  frame plus `path_not_enabled` / `fc_link_not_up` on its LPARs (`aix_path_health`), or an
  Ethernet adapter event plus `aix_network(host=...)` errors.

## Step 4: before maintenance or LPM (read-only checklist)

For "can we patch / reboot / move LPARs on frame X":
1. Frame state Operating, no open serviceable event that affects the hardware involved.
2. Firmware: activated == accepted, or a decision to accept first.
3. Every VIOS on the frame Running; for each client, paths through the partner VIOS
   (aix-vios-check Step 7).
4. LPARs `Running` without aix-mcp evidence: unknown, list them for a manual check.
5. Give a go / no-go with reasons and the open items. The change itself is done by people, in
   their tools, under change control.

## Never

No HMC command that changes anything: no `chsysstate`, `chsyscfg`, `chhwres`, `migrlpar`
(not even validate), `updlic`, `viosvrcmd`, `mksvcevent`, or anything starting with `mk`, `ch`,
`rm` or `upd`. These tools only read evidence files.
