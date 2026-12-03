# ON5XELTE standalone diagnostic experiment

## Scope and current status

Build validloader (the ON5XELTE uniLoader fork) with `CONFIG_EMBED_LINUX`
disabled: no Linux, synthetic kernel, DTB or ramdisk is linked. After board/console initialization it prints
`DIAGNOSTIC READY - validloader is running` and holds. This isolates loader entry
and visible console from the later mainline/Alpine init + SSH work.

The Actions workflow first runs this startup/relocation path on QEMU virt with
PL011. The rig's binary, ELF, config, exact command, emulator version, console
log and result are retained in the artifact. It then builds the phone target.
QEMU does not emulate the Samsung bootloader, SYSMMU, DECON, DSI or panel.
Neither a build nor a QEMU pass establishes a phone boot.

The operator subsequently supplied physical evidence of the final marker on the
SM-G570F at revision `33e1109` under the original uniLoader branding. Recovery
re-entry and a complete candidate-image comparison against the BOOT partition prefix also passed. This accepts the
standalone diagnostic only. Kernel-stage research and its separate test gates
are recorded in [on5xelte-kernel-smoke.md](on5xelte-kernel-smoke.md).

## Source-derived display hypothesis

Samsung's bootloader leaves a working video-mode scanout. Rather than assume
the J4 framebuffer address, read the live window registers and use only a
recognized un-cropped, full-screen mapping with supported pixel format.
Preserve panel power, clocks, timings, routing and triggers.

The local stock DT identifies ON5XELTE SWA rev04, DECON at `0x14830000`, display
SYSMMU at `0x14860000`, default window 0 and video mode. Its RAM and reserved
regions are used to exclude firmware reservations and our relocated loader.
Framebuffer writes are refused for unknown addresses, enabled/blocked SYSMMU,
color-map output, disabled window, crop, unsupported geometry or pixel format.
The zero SYSMMU control gate is conservative but not standalone proof of MMIO
liveness; gated-clock behavior remains a hardware experiment limitation.

Primary register source: `awab228/OmerKernel` commit
`7f38891b4b11370a58c58df8ab9e2f2e08f834d8`:

- `drivers/video/fbdev/exynos/decon_7570/regs-decon.h`: WINCON +0x50,
  VIDW_ADD0 +0x880, whole dimensions +0x130/+0x134, offsets +0x170/+0x174,
  geometry +0x230/+0x234, WIN_MAP +0x340 bit24. Pixel formats bits2..6.
- `decon_reg_7570.c:557-589`: addresses and whole dimensions written by the
  kernel; `decon_core.c:211-215`: inclusive bottom-right geometry.
- `drivers/iommu/exynos-iommu.h:98-106`: control offset0; disable0,
  enable5, block7, block-disable3. This diagnostic never changes that control.
- Contrary to the inherited J4 code, this source places trigger control at
  +0x6b0. Therefore this board never performs the J4 +0x70=0x1281 write.

## Boot-image contract

The private, hash-verified stock BOOT contains an ARM64 Image with text offset
`0x80000`, a legacy Samsung Android header, ramdisk and DTBH table. It is not
a modern Android header-versioned image. The loader's ARM64 header matches
that text offset and describes its complete memory footprint including its
relocation prelude. Relocation remains at `0x47000000`, outside stock declared
reserved regions; no payload is copied to the provisional Linux addresses.

`asarr22/android_device_samsung_on5xelte` at
`6546618ffec76a1c6e204cf7c97c556292d89798`, `BoardConfig.mk`, `mkbootimg.mk`
and `dtbhtool/bootimg.h` corroborate the legacy layout and separate DTBH.
The custom TWRP image known to boot on this phone has a 16-byte
`SEANDROIDENFORCE` footer. The stock cryptographic trailer cannot authenticate
a changed kernel and is not retained or claimed valid.

`scripts/package-on5xelte-diagnostic.py` runs locally, never in public CI. It
requires the verified stock image's SHA-256, validates the legacy header ID,
replaces only the kernel component, retains stock ramdisk/DTBH and other header
fields, recomputes the legacy SHA-1 and writes a single-member Odin TAR.
It checks image bounds, hashes and retained payload identity. Private stock
data is never an Actions input or artifact.

## First trial and recovery

Preconditions: demonstrated unlocked custom-image boot (TWRP), selected device
identity, verified BOOT/recovery backup plus private partition coverage,
stock firmware available, and an established BOOT-only restore route. The
operator has requested Download Mode notification before flashing. Do not
reboot into it automatically while recovery-side acquisition remains needed.

Write scope, once Download Mode/product/PIT have been checked: **BOOT only**.
Never repartition; never write the bootloader, PIT, EFS, RECOVERY or userdata.
Replacing BOOT temporarily replaces the normal Android boot path, not TWRP.
Userdata is excluded from backup and must not be formatted or wiped.

Acceptance: operator sees the board identity and final diagnostic marker on
the physical display. A screenshot/photo or exact screen transcription is the
verdict; USB silence does not prove a failed boot (this image has no USB stack).
Observe for at most 60 seconds, then return to recovery or restore BOOT.
Failure: explicit bootloader rejection isolates image acceptance; original
splash/no diagnostic leaves entry, register guards and scanout unresolved.
Preserve the exact image and observation before changing a single variable.
No watchdog, thermal, charger, audio or actuator changes are part of this test.
Do not mark the hardware test passed until it is actually observed.
