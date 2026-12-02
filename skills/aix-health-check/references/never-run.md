# Commands that change state: never run, never suggest during a check

A check only observes. If one of these is needed, the answer is "raise a change for a senior administrator", with
the evidence. This list is not complete: **anything not on a skill's read-only list is out of
scope**, even if it looks harmless.

## Devices, paths, adapters
`chdev` (any form, including `-P`, `-U`, VIOS `-perm`), `chdef`, `chpath`, `mkpath`, `rmpath`,
`rmdev`, `mkdev`, `cfgmgr` (including `cfgmgr -l`), `cfgdev` (VIOS), `manage_disk_drivers -d`
or `-o`, `cache_mgt`, `mkiscsi`.
Vendor multipath change forms: `pcmpath set ...`, `powermt restore`, `powermt config`,
`powermt set`, `dlnkmgr online`, `dlnkmgr offline`, `vxdmpadm enable`, `vxdmpadm disable`.

Looks read-only but is not:
- `lsmpio -o` sends I/O down every path, including failed ones; it can take minutes. A probe, not a read.
- `lsmpio -z` resets all path statistics (with `-a`, the adapter error and fpin counts).
- `lsmpio -q` sends SCSI queries to the device: senior administrator only.
- `bootlist` with any device list (with or without `-o`), `-i` (invalidates the list) or
  `-f <file>` **sets** the boot list. VIOS: `bootlist -mode normal <disks>` sets it too.
  Only `bootlist -m normal -o` with nothing after it reads (IBM docs, bootlist command).
- `seastat -c` clears per-client SEA statistics (SG24-7590 p.251).
- `entstat -reset` (VIOS) and `entstat -r` (AIX) reset adapter statistics, including the SEA
  failover counters (SG24-7590 p.241).
- `fcstat -z` resets adapter statistics and `fcstat -d` runs diagnostic mode. Only `fcstat fcsN`
  with no flags reads.
- `iostat -z` resets disk statistics *(verify)*.
- `fuser -k` and `fuser -K` kill or signal processes. `fuser -c`, `-d`, `-u`, `-V` only read.
- `smtctl` with `-m`, `-t` or `-w` changes SMT (SG24-7940 p.724). Only `smtctl` with no flags reads.
- `sysdumpdev -z` marks the latest dump as no longer recent (IBM docs). The dump rule below covers it.

## LVM, filesystems, boot, dump
`mkvg`, `extendvg`, `reducevg`, `chvg` (including quorum), `varyonvg`, `varyoffvg`, `importvg`,
`exportvg`, `syncvg`, `mirrorvg`, `unmirrorvg`, `mklvcopy`, `rmlvcopy`, `mklv`, `chlv`, `rmlv`,
`extendlv`, `migratepv`, `crfs`, `chfs` (including `-a size=` and `-a reclaim=`), `rmfs`,
`mount`, `umount`, `fsck`, `defragfs`, `bosboot`, `sysdumpdev` with any flag other than
`-l`, `-L`, `-e`, `sysdumpstart`, `alt_disk_copy`, `alt_rootvg_op`, `alt_disk_install`,
`multibos`, `mkps`, `rmps`, `chps`, `swapon`, `swapoff`.

## Files, processes, services
`rm`, `mv`, `cp` into system paths, `>` or `>>` redirects, `tee`, editors, `compress`/`gzip` of
logs, `kill`, `slibclean`, `renice`, `startsrc`, `stopsrc`, `refresh`, `traceson`, `tracesoff`,
`errclear`, `errlogger`, `errupdate`, `/usr/lib/errdemon` with options, `/usr/lib/errstop`,
`odmadd`, `odmchange`, `odmdelete`, `crontab -e`, `chuser`, `passwd`, `chsec`.

## Tuning
`vmo -o x=y`, `schedo -o x=y`, `ioo -o x=y`, `no -o x=y`, `nfso -o x=y`, `raso -o x=y`,
any `-p`, `-r`, `-d`, `-D` on those, `tunrestore`, `tundefault`, `smtctl -m|-t|-w`,
`lvmstat -e|-d`, `bindprocessor`, `wlmcntrl`.

## Recording and collection (write files, can be heavy)
`topasrec`, `topasout`, `xmwlm`, `nmon -f`, `topas -R`, `perfpmr`, `snap`, `trace`,
`sar -o`. aix-mcp already reads the recordings AIX keeps; do not start new ones.

## Software
`installp` (any, **including `installp -C`**), `geninstall` (including `-k`), `smitty update_all`,
`updateios`, `lppchk -u`, `rpm -i|-U|-e`, `dnf`/`yum` installs.
- `emgr` with `-e`, `-r`, `-C`, `-i`, `-m`, `-M`, `-U` or `-R` (install, remove, commit,
  concurrent apply, mount-install, remount, unmount, force-remove; IBM docs, emgr command).
  Read-only: `emgr -l`, `emgr -P`, `emgr -d`. `emgr -c` is a check *(verify)*.
- `instfix` without `-i` installs (e.g. `instfix -k <APAR> -d <device>`,
  `instfix -f <file> -d <device>`). `instfix -i`, `instfix -ik <APAR>` and `instfix -icqk <TL>`
  only query (IBM docs, instfix command; SG24-7296 p.211).

## Time
`ntpdate`, `chronyc makestep`, `setclock`, `date <value>`, VIOS `chdate`, `startnetsvc`,
`stopnetsvc` (SG24-7940 p.482), edits to `/etc/ntp.conf`, VIOS `/home/padmin/config/ntp.conf`
or chrony files.

## Partition and platform
`shutdown`, `reboot`, `halt`, HMC `chsyscfg`/`chhwres`/DLPAR, any `smitty` fast path (menus mix
views and changes).

## VIOS (padmin)
`chdev -dev`, `mkvdev`, `rmvdev`, `vfcmap`, `cfgdev`, `mirrorios`, `activatevg`, `extendvg`,
`chvg`, `cfgassist`, `viosecure` with change flags, `backupios`, `viosbr` (backup form; `-view`
is read-only, SG24-7590 p.406), `savevgstruct`, `snap`, `rmdev -dev`, `chpath`, `chtcpip`,
`mktcpip`, `chdate`, `startnetsvc`, `stopnetsvc`, `bootlist -mode normal <disks>`,
`errlog -rm <days>` (deletes error-log entries; `-rm 0` deletes all), `entstat -reset`,
`/usr/lib/methods/ethchan_config -f` (forces an EtherChannel or NIB back to the primary),
and `oem_setup_env` (gives a root shell: senior administrator only).

Cluster, Storage Scale, NIM and WPAR lists are in the **aix-cluster-checks** skill.
