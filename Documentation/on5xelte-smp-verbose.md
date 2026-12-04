# on5xelte SMP, native logos and real early framebuffer

Baseline: loader project 1d7035e9ce3249907a8a8aa27f7c662f3827437e, Linux v7.4-rc5 fe6ff8d5d675c01793b9f051d16055dd4aa75244. The corrected chosen ranges property reached the original Alpine 3.24.4 RAM-only init on the SM-G570F. Matching recovery and exact BOOT-prefix readback were verified.

## Scope and falsifiers

The accepted baseline already enables SMP and four possible CPU nodes. maxcpus=1 is the explicit secondary-start limiter. Keep the verified legacy PSCI/SMC IDs and all affinities unchanged. Produce paired candidates using one identical kernel and initramfs; only maxcpus=1 versus maxcpus=4 in bootargs differs. Physical secondary-start success requires actual online mask and cpuinfo count; QEMU HVC success does not establish Samsung SMC firmware behavior.

Use native CONFIG_LOGO_LINUX_CLUT224 and fbcon=logo-count:-1, so the number of Tux images follows online CPUs. Do not paint an arbitrary four-logo overlay. Require exact native palette/bitmap pixels and persistence through 100 lines of ordinary tty0 scrolling.

The ordinary simplefb platform driver probes after SMP. The optional on5xeltefb bootconsole validates the exact DT surface, no-map reservation, geometry, format and target before mapping. Derive its renderer from the pinned upstream EFI early console without fabricating EFI state. Use Normal-NC temporary rows, then early_initcall MEMREMAP_WC before SMP. keep_bootcon is necessary because dummy tty0 registers first. Stop/unregister the painter and memunmap its mapping before register_framebuffer can draw native Tux. Late cleanup is mandatory if simplefb never hands off. No controller/clock/power writes.

Retain both stock-runtime-confirmed banks: 0x40000000..0x7e400000 and 0x80000000..0xc0000000, totaling 2020 MiB. Preserve the 28 MiB firmware gap, all eleven in-bank no-map regions (211044 KiB), and the separate firmware memreserve. No evidence supports reclaiming them merely because a subsystem is unused. Report MemTotal/MemAvailable from the running candidate instead of calling all physical RAM allocatable.

## CI evidence

The workflow downloads the accepted baseline, verifies every archived hash and the pinned Linux tag/object identities, applies the patch pristine, resolves/compares configuration, compiles touched units first, then builds Image. No local kernel build.

The actual validloader executes in QEMU virt/Cortex-A53/GICv2/4 CPUs/2 GiB. QEMU DT, HVC PSCI and PL011 are explicitly labelled substitutions. It retains the phone RAM banks, no-map exclusions and framebuffer address. Tests cover one/four online CPUs, early console absent, rejected early format with working late simplefb, missing handoff, incoming cache-on repair, legacy cache-on refusal, and a deliberate first-Image BRK.

GDB hardware breakpoints capture actual framebuffer RAM before SMP, before handoff and before init. PTE walks check all discovered TTBR1 framebuffer aliases are Normal-NC, the temporary mapping disappears, the full early mapping disappears, and only the native framebuffer mapping remains. No claim is made about a complete arbitrary TTBR0 walk. Actual font glyphs prove live early text before SMP; a replayed late dmesg is insufficient. The handoff snapshot must contain the real SMP total. Native Tux pixels, CPU masks, Alpine init and post-scroll pixels are separate gates.

The missing-handoff fixture explicitly injects -ENODEV at simplefb_probe using GDB, only inside the labelled emulator run. It is not a phone patch. Failed or incomplete observations fail the job. Raw debugger, console, page tables, pixels, inputs and versions remain artifacts. Packaging requires --smp-verbose and the exact patch identity.

## Physical order

Preserve the physically accepted 1d7035e rollback. First test one CPU with the early console/native-logo kernel, then change only the DT CPU limit to four using the identical kernel/initramfs. Notify before every BOOT-only flash, enter Download using adb reboot download when matching recovery is reachable, and verify fresh USB identity/PIT. A successful upload is not boot acceptance. Require a photo of real early/native text and init CPU/memory summary, followed by matching TWRP and BOOT-prefix hash. No USERDATA, RECOVERY, PIT, bootloader or EFS write.

Runtime-fixture correction after CI 47313379098: kernel compile completed; the generated QEMU DT omitted bootargs when dumpdtb had no -append. Add an explicit fixture placeholder. Subsequent default runs reuse that exact compiled Image (SHA256 9b7e7e37818251bc050e930903395a46092c11f1c759fb1cc5581b54240b5987), ZIP digest/size/CRC verified and patch/config byte-matched; all runtime gates rerun. A changed kernel patch/config must use workflow_dispatch fresh_kernel=true. This source artifact has no runtime PASS claim.
