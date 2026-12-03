# Actual Linux primary-entry observation

The physical aceb517 trial showed successful copied-kernel/initramfs checks,
a moving virtual counter and the final loader BRANCH NEXT marker. No exception
was visible. This establishes neither actual Linux entry nor a later CPU hang.
Stock CPU affinities agree; timer IRQ ownership and later console remain separate.

This experiment changes only an opt-in kernel entry probe on official v7.4-rc5
(fe6ff8d5d675c01793b9f051d16055dd4aa75244). The exact upstream head.S and Kconfig
blobs are checked before the source patch applies. The only configuration delta
is ON5XELTE_ENTRY_STAMP=y. Loader source/configuration, original Alpine initramfs,
phone DT and physical placement are retained from the observed aceb517 baseline.
The kernel is explicitly modified for diagnostics, not pristine upstream.

A branch at actual primary_entry, before record_mmu_state, draws LINUX ENTERED
inside a magenta frame at the verified firmware framebuffer. The assembly uses
no stack/C calls/DT parsing/clock or display-controller reinitialization. It
preserves x0-x3 and x19-x21, issues DSB SY and intentionally holds. No kernel setup
or Alpine boot is expected. A visible marker proves primary_entry was reached;
no marker remains ambiguous until the visibility/entry assumptions are settled.

The first-source-entry hypothesis and falsifier were already identified in the
pinned OEM/LKML/mobile-family research: exact head.S controls the cutoff, EFI
screen-info earlycon is not supplied by this Android boot path, simplefb probes
later, and the inherited physical exception logger cannot cover MMU-on mappings.
No speculative timer, framebuffer-provider, memory reservation or barrier fix
is combined with the experiment. The previous FDT barrier discussion is already
implemented in the selected upstream revision.

## Observed result on SM-G570F

The operator photo from 2026-12-03 shows loader revision c711359 and the white
LINUX ENTERED marker inside its magenta frame. This confirms execution of the
modified kernel at actual primary_entry and visible framebuffer scanout on the
phone. The intentional stop is expected; later kernel setup, Alpine init,
network and SSH are not qualified by this observation. Recovery return and the
exact BOOT-prefix readback remain separately tracked in private host evidence.

## Reproducible software gate

J5 Prime actual Linux entry stamp fetches the previously successful baseline
artifact, checks every checksum, pins the tag/commit and applies the source patch
on a pristine kernel tree. The changed head.o compiles before the full Image.
The source patch, configuration, disassembly, compiler, System.map and layout
are retained. Original userspace and physical DT bytes are checked unchanged.

Fresh QEMU virt/Cortex-A53 instances use the same loader handoff with a C=1
fixture; only generic QEMU DT reserves framebuffer-address RAM. The probe-disabled
control replaces the single new branch with NOP and must reach actual Alpine
init while leaving that entire reserved framebuffer zero. The real probe-enabled
Image must produce the exact full framebuffer bytes, stop at its actual hold PC
and retain x0-x3. QMP pmemsave/register responses and raw console are retained.
A paused-before-run zero observation is required in both instances. Timeout,
missing data, unexpected exception or wrong PC/pixels are failures, never passes.
This models RAM/instructions, not Samsung display scanout.

Only the true probe-enabled Image enters the phone loader. The disabled-control
Image is a labelled QEMU fixture. Packaging requires --primary-entry-stamp and
checks its purpose, patch hash and both gates. Normal packaging rules remain
unchanged; the report explicitly says full init is not expected for this image.

## Physical trial

After fresh Download Mode confirmation, validate target/PIT and write BOOT only.
Observe for at most one minute; photograph LINUX ENTERED or the actual last lines,
then return to TWRP and verify the exact candidate prefix hash. Preserve the
previous full-init-capable images and recovery references. No storage, network,
SSH, power-management or other peripheral enablement is introduced here.
