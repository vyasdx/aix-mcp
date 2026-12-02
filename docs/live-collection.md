# Live collection over SSH (v0.2)

v0.2 can pull evidence from AIX hosts itself, so you no longer have to copy `.kh` files by hand.
The flow is:

1. `aix-mcp collect` runs on the management server. You run it from cron, AAP or by hand.
2. It connects over SSH to a non-root user on each host.
3. That user's key is tied to a forced command, `/opt/aixmcp/bin/dispatch`. It answers a fixed
   set of verbs and nothing else.

The **MCP server never holds the SSH key**. It still only reads the evidence directory, so an AI
client cannot cause a login to any host.

```
 cron / AAP ── aix-mcp collect ──ssh (key A)──▶ aixmcp@host: forced command dispatch
                     │                                   ├─ storage → sudo (1 exact rule) → collector
                     ▼                                   └─ perf    → /var/perf/daily + topasout (no root)
             evidence directory ◀── reads ── aix-mcp serve ◀── MCP client
```

## What the dispatcher allows

| Request | What runs on the host | Root? |
|---|---|---|
| `version` | Prints the dispatcher version, the short host name and the collector version | no |
| `storage` / `storage quick` | `sudo -n /opt/aixmcp/libexec/aix_storage_paths.ksh -k [-q] -o /var/aixmcp/storage` | yes, through one exact sudo rule |
| `perf list` | `ls -l /var/perf/daily`: lists the days that have recordings | no |
| `perf day YYMMDD` | Copies that day's recording to `~aixmcp`, runs `topasout -a` on the copy, prints the CSV, then deletes the copy | no |

Anything else is refused. That includes an empty request, upper case, `;`, `$()`, `..`, any
option such as `-x`, and any request longer than 32 characters. Every request is sent to syslog
(`user.info`, tag `aixmcp-dispatch`) with the address it came from. AIX does not log `user.info`
by default, so add a line to `/etc/syslog.conf` and run `refresh -s syslogd`:

```
user.info /var/adm/aixmcp.log rotate size 1m files 4
```

## Install on a host

Run as root. The installer copies `dispatch` and `aix_storage_paths.ksh` from the directory it
is run in:

```sh
ksh93 install_dispatch.ksh -k aixmcp.pub -f "10.1.2.3,10.1.2.4"
```

`-f` lists the management servers allowed to use the key. It is written into the key's `from=`
option. The installer:

1. Creates the user `aixmcp` with no password, so it can log in with the key only.
2. Installs `/opt/aixmcp/bin/dispatch` and `/opt/aixmcp/libexec/aix_storage_paths.ksh`, owned by
   root with mode 755.
3. Creates `/var/aixmcp/storage`, owned by root with mode 700. The host keeps its own last 10 runs
   there, including the raw output.
4. Writes one `authorized_keys` line:
   `command="/opt/aixmcp/bin/dispatch",restrict,from="…" ssh-ed25519 …`.
   The `restrict` option disables PTYs, port, agent and X11 forwarding, and `~/.ssh/rc`.
5. Adds one sudo rule, checked with `visudo -c` before it goes live:
   ```
   Defaults:aixmcp !requiretty, env_reset
   aixmcp ALL=(root) NOPASSWD: /opt/aixmcp/libexec/aix_storage_paths.ksh -k -o /var/aixmcp/storage, \
                               /opt/aixmcp/libexec/aix_storage_paths.ksh -k -q -o /var/aixmcp/storage
   ```

It needs `sudo` from the AIX Toolbox. It asks `sudo -V` where the policy file lives (normally
`/etc/sudoers` with `@includedir /etc/sudoers.d`).

To remove everything it created: `ksh93 install_dispatch.ksh -r`.

At scale, push the same steps with Ansible or AAP. The steps are idempotent, so an Ansible role
is a thin wrapper (on the roadmap).

## Collect from the management server

```bash
aix-mcp collect hosts.txt --evidence-dir /srv/aix-evidence --key ~/.ssh/aixmcp \
        --parallel 16 --perf-days 7
```

The command:

* uses the system OpenSSH with `BatchMode=yes` and `StrictHostKeyChecking=yes`. Host keys must
  already be in `known_hosts` (or in the file you pass with `--known-hosts`); nothing is
  trusted on first use.
* runs at most `--parallel` hosts at a time.
* fetches only days it doesn't already have, plus today, which is still growing.
* writes `<evidence>/<host>/<host>_storage_<UTC>.kh`, `<evidence>/<host>/perf/<host>_<YYMMDD>.nmon.csv`
  and a run report, `<evidence>/last_collect.json`. Files are written to a temporary name and
  renamed, so the MCP server never reads half a file.
* keeps only the newest storage run next to the host's folder and moves older runs to
  `<evidence>/<host>/history/`, which `aix_changes` compares against. `--keep-days`
  (default 14; clients often choose 7 or 14; 0 keeps everything) sets how long history and
  performance files are kept. History keeps every run of the last 24 hours, then one run per
  day. Each step is a rename or a delete of a whole file, and the new run is in place before
  the old one moves, so a reader never finds a host without evidence.

  Disk use: a storage run is about 5 to 30 KB. With collection every 15 minutes and 14 days
  kept, that is about 110 files per host, roughly 1 to 3 MB per host.
* exits 0 when every host is `ok`, 1 otherwise, and 3 when another run holds the lock.
  Failed requests are listed, never hidden.

### Slow, hung or struggling hosts

A host that is thrashing on paging space, or has a hung NFS mount, must never stall the
collection or be pushed harder. Every layer has its own limit:

| Where | Limit | Default | What happens |
|---|---|---|---|
| Management server, connect | `--connect-timeout` | 10 s | TCP connect and SSH handshake; then the host is marked failed |
| Management server, idle link | SSH keep-alive | 15 s × 3 | A session that stops answering is closed |
| Management server, per request | `--timeout` | 180 s | The request is killed and recorded as `timeout` |
| Management server, per host | `--host-budget` | 300 s | No new request starts once the budget is used |
| Management server, fail-fast | always | | After the first timeout or SSH failure the host gets no further requests in that run |
| Management server, back-off | `--no-backoff` to turn off | 10 min, doubling to 4 h | A host that failed is skipped until its retry time. A single-host run (`aix-mcp collect host-07`) never backs off |
| Management server, overlap | lock file | | A multi-host run will not start while another is running (stale after 2 h) |
| Host, dispatcher | per command | list 20 s, copy 30 s, `topasout` 120 s | The command and its children are killed; the request fails with `timeout` |
| Host, storage collector | `-t`, `-b` | 10 s per check, 120 s per run | A slow check is killed, abandoned and recorded as MISSING with the command to run by hand |

On the host, every query command is called by its **absolute path**, found once at start in
its standard location (for example `/usr/sbin/lspath`, `/usr/bin/lsmpio`). PATH is never
searched for them, and a command that is not installed is recorded as NA ("not installed")
instead of being run. The storage `.kh` file lists any base commands it could not find
(`H|commands_not_found|`). The collector never runs `df`, `ls`, `stat` or `find` inside a
remote (NFS, CIFS, autofs) mount, and runs at the lowest priority (`renice 19`).

### Logs and the estate status

Everything is kept in the evidence directory, so a central share holds the whole record:

| File | Written by | Contents |
|---|---|---|
| `_logs/collect.jsonl` | `aix-mcp collect` | One `collect_run` line per run (who ran it as `user@machine`, when, options, counts) and one `collect_host` line per host (status, files stored, errors, why it stopped) |
| `_state/collect_state.json` | `aix-mcp collect` | Per host: last attempt, last success, consecutive failures, last error (used for back-off) |
| `_status/collection_latest.txt` | `aix-mcp collect`, `aix-mcp status --write` | Collection status per host with the reasons |
| `_status/health_latest.txt` | the same | Host health per host with the reasons |
| `_status/status_latest.json` | the same | Both views, machine-readable |
| `_logs/status.jsonl` | the same | One line per refresh: counts for both views, the red hosts of each and the unknown-health hosts, so the history is kept |
| audit log | `aix-mcp serve --audit-log` | One line per MCP tool call: who (OS user, machine, process), which AI client, which tool and arguments, rows returned, errors, time, trace id |
| syslog on each host | dispatcher | `aixmcp-dispatch` lines: peer address, request, result, seconds |

Two separate views, never merged (`aix-mcp status DIR --view collection|health|both`, and
the MCP tools `aix_collection_status` and `aix_host_health`):

| | Collection status: did we get good data? | Host health: what does the data say? |
|---|---|---|
| Owner | Automation / tooling (SSH, keys, scheduler, network) | AIX operations |
| RED | Last collection failed (unreachable, timed out, refused), backed off, no storage evidence, or evidence older than `--stale-hours` (default 24) | A finding at `--red-severity` (default `high`, e.g. a disk with no working path) |
| AMBER | Partial collection, or checks that did not answer | Medium findings |
| GREEN | Complete and fresh | Nothing at medium or above |
| UNKNOWN | | No storage evidence, or older than the stale limit: health cannot be judged. The last known findings are still listed |

Health is judged from the newest good evidence. If the latest collection failed but the
evidence is still inside the limit, the health reasons say how old the picture is.
`aix-mcp status` exits 0 (all green), 1 (amber or unknown) or 2 (red), so a monitoring tool
can run it.
For the audit log on a shared server, give each person their own file:
`aix-mcp serve --audit-log /central/logs/aix-mcp/audit/{user}.jsonl`.

Measured on an AIX 7.3 TL4 LPAR on PowerVS:

| | |
|---|---|
| First pass (storage evidence plus 3 days of history) | 5.2 s |
| Next pass (incremental) | 3 s |
| `storage quick` on the host | 0.7 s |
| One day of history | about 290 KB of CSV, converted by `topasout` in 0.02 s |
| Storage collector 0.3 (absolute paths), on the host | 1.6 s elapsed, 0.2 s CPU; 30 checks OK, 3 NA, none missing |
| Full pass with collector and dispatcher 0.3 (storage plus 2 days) | 4.0 s |
| Dispatcher timeout on a hung command (limit 3 s) | killed after 4 s, nothing left running |

## Security checks done on the lab LPAR

| Attempt | Result |
|---|---|
| `id`, `storage; id`, `storage $(id)`, `perf day ../../etc`, `STORAGE`, `version -x` | Refused by the dispatcher |
| Interactive login or PTY | Refused: the forced command always runs, and no PTY is given |
| TCP forwarding (`-L`) | `administratively prohibited` |
| `sudo -n /usr/bin/id` as aixmcp | Password required. The rule covers nothing else. |
| The collector run by sudo with other arguments | Password required |
| `AIXMCP_TEST_BIN=/tmp/evil sudo …` | The hook is ignored (`env_reset`, and the collector drops hooks when elevated). The fake binary never ran. |

## Using RBAC instead of sudo (not tested yet)

Sites without sudo can give the collector its privileges through AIX enhanced RBAC instead: an
authorisation, a role that holds it, and `setsecattr -c` on the collector with `euid=0` and
`accessauths`. The collector is ready for this: it ignores the test hooks whenever the real and
effective uid differ. The exact commands will be published once they have been tested on a lab
LPAR.
