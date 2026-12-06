# validloader PFM v1

PFM-only implementation. Normal/Flash are unchanged. Host entrypoint:
`tools/validloader-host/validloader-pfm.py`. `--programmer` is optional in an
interactive terminal: the client asks for its path. Missing programmer in a
noninteractive invocation fails with an option hint. Cancellation does no USB IO.

Authentication: TLS1.3 pinned device certificate plus an Ed25519 nonce proof
bound to the board, device challenge and exact programmer container digest.
The independently signed programmer.bin is a separate AArch64 ELF container.
This is software key authentication, not ROM/TrustZone attestation.

Storage commands are available only after both gates. Backend uses the signed
native executable; no shell command from the host is evaluated. Regions are
explicit device nodes or verified partition labels, bounded and sector aligned.
No mount or modification of Android userdata is performed automatically.

Examples (global options precede the command):

```
python3 validloader-pfm.py --programmer programmer.bin partitions
python3 validloader-pfm.py read --partition BOOT --out BOOT-backup.img
python3 validloader-pfm.py hash --partition BOOT
python3 validloader-pfm.py read --device mmcblk0 --out emmc-full.img
python3 validloader-pfm.py --programmer programmer.bin write --partition BOOT --input boot.img --pad-to-sector --receipt boot-write.json
python3 validloader-pfm.py write --device mmcblk0 --input emmc-full.img --receipt emmc-write.json
python3 validloader-pfm.py status
python3 validloader-pfm.py reboot recovery
```

`--partition` accepts the listed `name` or `node`. The client does not assume a
partition map from another phone. `--offset`/`--length` use bytes (decimal or 0x).
`--pad-to-sector` explicitly zero-pads a final partial sector; its readback hash
covers the padded image. Readback of the original file prefix remains a separate
check. Whole-card writes use successive bounded RAM transactions; each is
received fully and hashed before writing, fsynced and independently read back.
They are not atomic. The default device transaction limit is 64 MiB. A batch
keeps receipts per range. After an uncertain result use status/read/hash before
any retry; writes never retry automatically. Output dumps are exclusive and
mode 0600; interrupted dumps retain a `.partial-*` name.

Connection config (`pfm-connection.json`, private mode 0600) contains paths to
`client_key`, `programmer_public_key`, `ca`, plus `device_fingerprint` (DER cert
SHA256) and `usb_path`. It does not contain the private key bytes. Programmer
signing keys and client credentials are never copied into a release.

PFM owns USB exclusively and stops Dropbear while active. New device packages
use a dedicated ECM function and a TLS-only PFM service on 172.31.57.2:45873,
bound with SO_BINDTODEVICE to vldusb0. The sole permitted peer address is
172.31.57.1 on this dedicated /30. There is no DHCP, DNS, routing or LAN listener.
The host selects its physical USB connector, validates the PFM descriptor and
its associated network interface, and binds the existing /30 host address.
The same pinned TLS1.3, Ed25519 client proof and signed programmer gates apply.
This transport is PFM, not an SSH command tunnel or unauthenticated mass storage.

The client defaults to --transport auto: it selects USB ECM or legacy direct
bulk from the enumerated function on the selected connector. There is no
transport fallback after a read/write error. Explicit --transport usb-ecm and
--transport bulk remain available. Legacy bulk is experimental: large physical
reads produce EPROTO on this board. Its reconnect path now issues SET_INTERFACE
before START, because this DWC3 implementation has no FIFO flush operation.

Leaving PFM removes its function and releases the normal supervised USB SSH
configuration. The supervisor treats PFM handover separately from a crash, so
an intentional mode change does not build a 30-second crash backoff.
Disconnected sessions lose authorization. An authenticated transaction receipt
remains in RAM across reconnect, not across power loss.

Physical read-only acceptance on SM-G570F, 2026-12-06: two complete 32 MiB BOOT
reads matched device-side SHA256 and the flashed payload; one transfer took
3.77 seconds including client startup. Eleven checks passed, including wrong
client/programmer rejection, intentional interrupted read and fresh authorized
reconnect, whole-card range read, closed SSH port in PFM, and exit restoring SSH
on the same boot in 1.5 seconds. These were RAM-installed changes on an unchanged
kernel/BOOT. Persistent installation and a physical PFM BOOT write are pending;
no physical eMMC write is claimed by these read-only results.

The inherited wear guard refuses automatic writes when life_time is unknown,
outside 0x01..0x0a, or pre_eol_info is not 0x01. PFM auth does not override that
policy. Reading is still available. Known worn hardware needs a separately
recorded operator write policy before a real write can be qualified.

Test boundary: protocol/TLS/native file fixtures are local. Real AArch64 fixture
execution belongs exclusively to GitHub Actions. Neither proves FunctionFS USB,
physical eMMC write, exit/re-entry, or BOOT acceptance on the handset. Those
results are recorded separately. Production programmer rejects regular files;
PFM_FILE_FIXTURE is compiled only for temporary test executables.
