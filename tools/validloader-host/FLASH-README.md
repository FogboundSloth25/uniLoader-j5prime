# validloader USB and Flash CLI (Linux)

Run `python3 validloader.py devices`, then use `--usb-path 1-7` if more than one
phone is attached. The CLI checks the physical USB interface and the dedicated
172.31.57.0/30 route. If the host address is missing, it prints the two `ip`
commands to configure that interface. It never changes a default route or DNS.

```
python3 validloader.py status
python3 validloader.py mode flash
python3 validloader.py mode pfm
python3 validloader.py mode boot
python3 validloader.py inspect nura-on5xelte.zip
python3 validloader.py flash nura-on5xelte.zip --erase-userdata
python3 validloader.py flash nura-on5xelte-update.zip
python3 validloader.py resume nura-on5xelte-update.zip
python3 validloader.py flash nura-on5xelte-update.zip --kernel-only
python3 validloader.py factory-reset --yes-erase-user-data
```

`--erase-userdata` formats the entire USERDATA partition for the first Nura
installation and destroys its previous contents. Ordinary updates preserve home,
settings and the declared application state. Factory reset removes user data and
settings while keeping the installed OS. These operations do not securely erase
physical flash pages. Boot from the menu or CLI first reboots the phone, then
validloader uses kexec to enter Nura. A USB cable ordinarily opens the menu; the
explicit Boot request overrides this once.

The package signature is required. To intentionally install one unsigned package,
press Volume Up and Volume Down together in the loader, then add
`--allow-unsigned`. That physical exception is bound to one manifest. USB mode
commands themselves need no key or physical confirmation.

A disconnected upload resumes from durable verified chunks. After a disconnected
BEGIN, the client never repeats formatting automatically. If no transaction was
created, inspect status and deliberately start again. Use `resume` for an
interrupted installation; use `flash` for a new or repeated installation. A fresh
installation of the same ZIP replaces a rootfs that changed while Nura ran.

To install an optional loader component, use the explicit flag below. The CLI
prints the mandatory BOOT replacement warning, verifies the Nura installation,
then enters PFM and invokes the existing authenticated client:

```
python3 validloader.py flash nura-on5xelte.zip --update-loader \
  --pfm-config pfm-connection.json --programmer programmer.bin \
  --loader-receipt loader-write.json
```

Keep programmer.bin separate. It and the client credentials must match the
provisioned phone. Raw BOOT writes are never retried automatically after a missing
acknowledgement. Keep the receipt and inspect authenticated PFM status/readback
before deciding what to do. Mode control grants no access to raw eMMC.

Media health checks remain enabled. A device reporting end-of-life wear blocks
writes by default. Separate owner-signed policies can authorize either only
USERDATA filesystem operations or one raw PFM transaction bound to the exact
card, current boot, partition, range, expiry and SHA256. The policies cannot be
used interchangeably. `validloader-media-policy.py --help` prepares such a file;
it never deploys it. Generating or including a policy requires the owner's
explicit scoped authorization. No example policy or signing key is distributed.

All target kernels, ARM64 runtime execution and QEMU validation belong to GitHub
Actions. A passing software fixture is not hardware acceptance or proof that
Phosh rendered on the physical phone. See release acceptance evidence for the
specific ZIP and loader hashes before deployment.
