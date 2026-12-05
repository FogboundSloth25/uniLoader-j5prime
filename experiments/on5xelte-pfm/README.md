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

The daemon is exclusive with USB SSH. Entering PFM stops its SSH child and
replaces its own ECM function with FunctionFS; leaving restores the normal
supervised SSH configuration. A vendor/interface START control transfer starts
a fresh TLS epoch, enabling reconnect without requiring physical cable removal.
Disconnected sessions lose authorization. An authenticated transaction receipt
remains in RAM across reconnect, not across power loss.

The inherited wear guard refuses automatic writes when life_time is unknown,
outside 0x01..0x0a, or pre_eol_info is not 0x01. PFM auth does not override that
policy. Reading is still available. Known worn hardware needs a separately
recorded operator write policy before a real write can be qualified.

Test boundary: protocol/TLS/native file fixtures are local. Real AArch64 fixture
execution belongs exclusively to GitHub Actions. Neither proves FunctionFS USB,
physical eMMC write, exit/re-entry, or BOOT acceptance on the handset. Those
results are recorded separately. Production programmer rejects regular files;
PFM_FILE_FIXTURE is compiled only for temporary test executables.
