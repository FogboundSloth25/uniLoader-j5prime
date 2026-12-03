# Samsung Galaxy J5 Prime (SM-G570F / ON5XELTE)

## Initial compile-check stage

This section records the initial compile-only milestone. The current hardware
experiment is described in [on5xelte-diagnostic.md](on5xelte-diagnostic.md).

This fork is preparing uniLoader for a mainline Linux + Alpine Linux port.
The selected userspace goal is SSH started by init. Kernel, Alpine release,
initramfs, USB networking, SSH provisioning and boot-image assembly are future
stages. No hardware boot has been attempted by this change.

The `J5 Prime uniLoader compile check` Actions workflow builds the dedicated
`on5xelte_defconfig`, not the J5 (2015) or J7 Prime configuration. Artifacts
contain the raw loader, ELF, compressed loader, resolved configuration, symbols,
toolchain versions, input hashes and SHA256SUMS. They are explicitly **compile
checks, not flashable boot images**. No kernel build runs in this stage.

uniLoader embeds its payloads at link time. Until real kernel/DTB/initramfs
inputs exist, the workflow uses a tiny AArch64 wait loop, a synthetic DTB and
an empty initramfs. These fixtures must never be treated as a Linux boot test.
The initial board is deliberately headless and performs no board MMIO writes.

## Evidence and applicability

- Operator identifies the phone as SM-G570F with unlocked bootloader, stock
  Android and TWRP; recovery access was confirmed with a selected ADB transport.
- Recovery properties identify `on5xelte`, `universal7570`, TWRP 3.7.0_9-0.
  Recovery's Android properties do not identify the installed stock OS release.
- A private read of the BOOT partition was checked against the device's SHA-256.
  Its kernel has an ARM64 Image header, despite recovery's `armv8l` uname.
- Stock BOOT carries separate ON5XELTE SWA rev00 through rev04 DTBs. The active
  board revision and matching stock DTB still need to be reconciled.
- Recovery framebuffer reports 720x1280, 32 bits/pixel, 2880-byte line length.
  Its physical address at bootloader handoff has **not** been established.
- Addresses in the compile configuration come from upstream's J4/Exynos7570
  target. They are provisional, not a validated ON5XELTE memory layout.
- Upstream baseline: `974f08b4a27f21f02e223f6297710dc6e10882ee`, particularly
  `configs/j4lte_defconfig`, `board/samsung/board-j4lte.c`,
  `soc/exynos/exynos7570.c`, `README.md`, `arch/aarch64/` and Kconfig build docs.

## Research ledger (2026-12-03)

| Question / source | Result and remaining gap |
| --- | --- |
| Existing port / this fork at baseline above | Exynos7570 and J4 target exist; no ON5XELTE target. Existing all-device CI embeds zero-filled fixtures and publishes no artifacts. |
| Device board authority / private stock BOOT and recovery DT | ARM64 image and ON5XELTE board family confirmed. Private captures are not redistribution inputs. Active revision and framebuffer handoff remain open. |
| uniLoader upstream / GitHub code query `on5xelte repo:ivoszbg/uniLoader` | No match returned. Scope is that query, not proof no external port exists. |
| Linux upstream / GitHub code query `exynos7570 repo:torvalds/linux` | No match returned. Full mainline enablement research is deferred to the kernel stage; this is not a support verdict. |
| OEM source lead | `awab228/OmerKernel` and `asarr22/android_device_samsung_on5xelte` found by GitHub search; not yet matched to installed stock version or used for implementation. |
| Boot/image tooling | Existing Makefile and AArch64 link/load sources read at the baseline. No boot-image packaging is performed. Actions are pinned to official checkout v5 and upload-artifact v4 commits. |
| Broader source sweep | Samsung mainline collaboration, LKML/Patchwork, exact OEM release, AOSP image tooling, postmarketOS, Halium/UBports, Mobian, Alpine and sibling boards remain pending before hardware enablement. Apple/UEFI/Windows Phone boot paths do not describe this target. |

## Before any phone boot

Resolve actual board revision, stock image layout and installed stock release;
check backup coverage and restoration; validate reserved memory and framebuffer
ownership; establish a real kernel's boot protocol and a post-boot observation
channel. Do not copy J4 panel/MMIO behavior merely because the SoC matches.
Operator-reported EUB recovery is not a demonstrated restore in this session.
No userdata loss, repartitioning, flashing or reboot is authorized by CI.

Keep device-specific dumps, serials, identifiers and calibration outside Git and
outside Actions artifacts. No stock binary or private capture is uploaded by
this workflow. A passing build proves compilation and artifact integrity only.
