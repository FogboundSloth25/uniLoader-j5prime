# MMU-enabled checkpoint through actual validloader

The c221e55 physical photo shows MMU PREPARED after __cpu_setup; matching TWRP
and the exact BOOT-prefix hash passed. This is the accepted previous boundary.
The next opt-in diagnostic branches immediately AFTER BL __enable_mmu in
__primary_switch. The earlier hold is absent. Green MMU ENABLED means drawing
was reached with the new mapping; later kernel setup and Alpine are not expected
in this hold-only phone image.

## Mapping and capacity contract

Base remains torvalds/linux fe6ff8d5d675c01793b9f051d16055dd4aa75244/v7.4-rc5.
Exact head.S, map_range.c, kernel-pgtable.h and Kconfig blobs are checked before
patch application. Only ON5XELTE_MMU_ON_STAMP=y is added to the smoke config.
Despite configured VA52/PA52/LPA2, initial IDMAP_VA_BITS is48/root0 for4K pages.

The drawing window page cover is [0x672a3000,0x672fd000),90 pages, within the
accepted firmware framebuffer. Initial map_range adds an identity mapping with
PROT_NORMAL_NC|PTE_DIRTY: privileged RW, AF, shared, PXN/UXN. This follows the
selected ARM64 simplefb/ioremap_wc Normal-NC convention. No framebuffer WB alias
is introduced; MMU/cache stay enabled and DSB completes the pixel stores.

Four conservative extra pages are reserved in INIT_IDMAP_DIR_SIZE. Before the
new mapping, a local-WFE fail-closed guard checks remaining allocation capacity
and excludes kernel/framebuffer overlap. The advanced ptep is returned to the
original head.S cache-invalidation path. Built Image must contain a zero table
pool and remain within the reviewed load/TIMA margin.

Mapping is added only for pg_dir==init_idmap_pg_dir && clrmask==0, excluding both
LPA2 remap calls. INIT_DIR_SIZE and the temporary pool are unchanged. The
stackless integer-only renderer/font/hold remain in .idmap.text and preserve
x0/x19-x21. No display-controller, clock, power or timer programming is added.
The old physical loader VBAR is not mapped into this new MMU state: absence of
its exception output cannot establish absence of a fault. Missing green pixels
remain ambiguous across enablement, new mapping, probe and physical visibility.
A photo proves arrival at the drawing, not completion of later register samples.

## What QEMU actually executes

QEMU receives a raw validloader binary through -kernel; that loader performs
payload copy, FDT initrd edits, cache preparation and the actual branch to Linux.
Every fixture's embedded Image/initramfs/DT bytes are checked by built loader
symbols. The enabled Image is the same complete Image embedded in the phone
loader. The NOP control differs only at the newly inserted probe branch.

Four Cortex-A53/virt/GICv2 cases are retained:

- Enabled and NOP-control arms with the existing incoming-C1 repair fixture.
- Enabled and NOP-control arms with artificial cache fixture OFF and the phone
  TEXT_BASE0x47000000 / outer Image text_offset0x80000.

All still use QEMU board/PL011 and a generic DT/PSCI/RAM model. Samsung board,
legacy wrapper/SBOOT/TrustZone/DECON/panel and physical coherency are outside this
model. Link/header alignment improves software coverage, not hardware emulation.

Positive gates require exact full framebuffer bytes, actual SCTLR.M/C/I=1,
correct EL1/FDT/boot-mode and boot_args, and two real hold-PC/RAM observations.
The captured TTBR0 tree is walked: every FB page must be identity/Normal-NC/RW/
XN/AF/shared with installed MAIR byte0x44, DS=0, invalid adjacent guard pages,
no broader framebuffer alias, all table pointers within the reserved pool and
observed high-water within its end. Initial TTBR1 must point at the expected
empty reserved table. Both NOP controls must run actual Alpine init and leave
reserved framebuffer RAM zero. QEMU success is not a physical phone boot pass.

Touched head/map_range/map_kernel units compile before full Image. Complete
fixtures and raw QMP/RAM/table/console evidence remain in the full Actions
artifact; a separately checksummed compact phone-delivery artifact avoids
retransferring duplicate kernel/initramfs and large zero RAM dumps.

## Physical trial

Private BOOT packaging requires --mmu-on-stamp and all four gates. Keep accepted
c221e55 and stock BOOT/TWRP recovery references. Fresh operator Download Mode
confirmation and target/PIT validation precede a single BOOT-only write.
Photograph MMU ENABLED/green or actual last lines within one minute, return to
matching TWRP and verify the exact new BOOT prefix. No storage, network, SSH or
power-management capability is claimed by this diagnostic.
