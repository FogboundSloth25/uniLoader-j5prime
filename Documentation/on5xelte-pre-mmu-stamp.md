# Post-CPU-setup pre-MMU checkpoint

## Accepted starting point

The SM-G570F/on5xelte photo at c711359 shows the actual modified Linux
primary_entry drawing LINUX ENTERED inside its magenta frame. Return to the
matching TWRP and the exact 12105744-byte BOOT-prefix SHA256 also passed.
This accepts first kernel entry and that display surface, not normal boot.

Loader revision 55db3e6 contains the operator-requested validloader banner and
"because bootloader shouldn't be complicated." Compile and real kernel-handoff
QEMU gates passed for that display-only change. New raw loaders retain that
same source/configuration, with only the embedded kernel diagnostic changed.

## Hypothesis, source basis and falsifier

Base kernel is torvalds/linux fe6ff8d5d675c01793b9f051d16055dd4aa75244,
tag v7.4-rc5. head.S blob d6ba3c0af811901595f13455dca38bd16890444e and proc.S
blob 62e790a2a779c28c9fcbdd4bd1788564f748edaf establish the ordering:
record_mmu_state, preserve_boot_args, early idmap/cache work, init_kernel_el,
__cpu_setup, __primary_switch, __enable_mmu. The new opt-in branch is AFTER
BL __cpu_setup and BEFORE the original B __primary_switch. It does not carry
the earlier primary-entry hold.

__cpu_setup prepares translation-control registers but returns the future
SCTLR_EL1 value in x0 without applying it. x21 is now FDT, x19 entry-MMU state,
x20 boot mode. The scratch-only, stackless integer renderer preserves these
live values. It does not use FP/SIMD (CPACR_EL1 was reset), DT parsing, timers,
C calls, display-controller or clock writes. Only the verified firmware
framebuffer allocation is written. After DSB SY it samples actual SCTLR/TCR/
MAIR/CurrentEL into scratch x4-x7 and holds; x0 remains the FUTURE SCTLR value.

Distinct cyan MMU PREPARED pixels prove arrival after CPU setup, not actual
MMU enablement. A photo proves the drawing occurred, not completion of later
MRS samples or the exact hold PC. Missing pixels remain ambiguous across the
newly traversed interval and the visibility assumptions; they do not identify
__cpu_setup alone, a timer fault, or a hardware deadlock.

Existing pinned OEM/stock, Samsung ownership, AOSP image, LKML/Patchwork and
mobile/distribution evidence was narrowly refreshed in the private research
ledger. No extra cache/barrier/peripheral fix was selected. The old FDT barrier
and DAIF fixes are already in the base and do not justify another change.
The loader physical exception logger still ends at the MMU mapping boundary.

## Software gate

The dedicated Actions workflow starts from a pristine exact tag, checks source
blobs and applies only pre-mmu-stamp.patch. Its sole kernel config delta is
ON5XELTE_PRE_MMU_STAMP=y. head.o compiles before the full Image. Original phone
DT, Alpine initramfs and loader configuration are checked byte-identical to the
qualified branded baseline.

Built System.map and Image instructions must identify BL __cpu_setup, the new
B probe, the unchanged B __primary_switch and the original BL record_mmu_state
at primary_entry. The exact prepared SCTLR and EL1 constants are read from
assembled literals in that same Image, not guessed from monitor formatting.

Fresh QEMU virt/Cortex-A53 instances reserve framebuffer RAM only in their
explicit generic-board DT. Paused-before-run framebuffer must be zero.
Enabled case: require exact cyan-frame/text bytes, actual held PC, preserved
x0/x19-x21, actual sampled M/C/I=0, EL1h and DAIF masks, and saved boot_args
[FDT,0,0,0] dumped from the built-symbol physical address. No Alpine marker is
expected with the deliberate hold.
Disabled control: NOP only the new branch. The original tail branch remains;
actual Alpine init must run and all reserved framebuffer bytes stay zero.
QEMU checks code, RAM and register contracts, not Samsung MMIO/firmware or the
new physical scanout boundary. Only the enabled Image goes into the phone
loader; control fixtures must never enter a phone BOOT.

## Physical trial and recovery

Private legacy BOOT packaging requires --pre-mmu-stamp and all recorded gates.
Notify the operator before Download Mode, check fresh target/PIT, write BOOT
only. Do not touch RECOVERY, PIT, bootloader, EFS or userdata. Photograph cyan
MMU PREPARED or the actual last lines within one minute, then return to TWRP
and verify the exact new BOOT-prefix hash. Keep the accepted c711359 image and
stock BOOT/TWRP restore files. No actual MMU-on, init, block-storage, network,
SSH, charger or power-management capability is claimed by this trial.
