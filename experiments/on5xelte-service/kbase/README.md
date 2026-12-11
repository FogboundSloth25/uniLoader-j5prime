# Exynos7570 stock-Mali compatibility kernel prototype

This is a source port under validation, **not an installed GPU fix**. The
dedicated Actions job compiles every driver object against the exact Nura Linux
revision. It deliberately emits no flashable BOOT/rootfs and does not call a
relocatable `.o` a working kernel module.

Sources:

* Linux `fe6ff8d5d675c01793b9f051d16055dd4aa75244`.
* Generic kbase: LibreELEC/mali-midgard
  `2c2accf67356463ee661627b8705429256011dcb`, r28p0, UK11.13. Its existing
  same-major negotiation accepts the stock client's UK11.5 request. No version
  spoofing or ioctl-success stubs.
* Board/UAPI reference: awab228/OmerKernel
  `7f38891b4b11370a58c58df8ab9e2f2e08f834d8`,
  `drivers/gpu/arm/t72x/r22p0`. This source reads texture word3 at `0x0bc`
  and serializes it as GPUPROP80/81. The handset-only port preserves real
  register-backed values. Extending the array changes the old pre-UK11
  property layout; this candidate targets the verified stock UK11.5 client.

`linux74.patch` is applied to the pinned kbase source repository, not directly
to Linux. `mm-export.patch` applies to the pinned Linux tree: it exports the
existing GPL `vm_unmapped_area` helper so a module can retain the kernel's
current stack-gap policy. GPU shader and SAME4GB restrictions are checked on
top of that search, with a decreasing upper limit on rejected candidates.

The port updates shrinker ownership, user-page pin/unpin lifetimes, partial DMA
unwind lengths, VMA flags, timers, file references, dma-resv fences and dma-buf
CPU mappings. The original generic source contained a NULL mapping in its
external-resource debug copy; this is replaced with real iosys-map copying and
balanced CPU access, with errors propagated.

This profile binds only on5xelte/Exynos7570, requires its existing calibrated
TMU guard, G3D domain, BUCK1 supply and core clock before GPU MMIO, and keeps
external resource votes until teardown. No rate/voltage changes or copied
Samsung DVFS/CAL/BTS routines. Dummy generic runtime-PM callbacks are omitted;
system suspend is refused pending a separately qualified restore path.
Panfrost and kbase are mutually exclusive in Kconfig and in the resolved build
configuration. Inherited simpledrm presentation remains a separate device.

Remaining acceptance gates:

1. All objects compile; genuine module modpost/link against the matching full
   kernel's `Module.symvers`, without missing-symbol bypasses.
2. Matching full kernel with COMPAT/4K pages, physical calibrated temperature
   telemetry and recovery/control channel.
3. ARM32 Bionic `/dev/mali0` VERSION_CHECK/GPUPROPS, actual T720 identity and
   no reset/MMU fault loop.
4. Tiny real-Mali EGL pbuffer readback and GLES3.1 compute, paired with actual
   GPU job/IRQ evidence. No software renderer or GLES-version overrides.
5. ARM64 virpipe → ARM32 Bionic worker using that real GPU, then ARM64 Phoc/
   Phosh allocator/presentation and physical artifact/performance checks.

Proprietary firmware/runtime files remain in the private host workspace;
none are included in this repository or public Actions artifacts.
