# ARM32 stock Mali with ARM64 Nura

Status: compatibility bring-up, not an installed graphics driver.
The existing aarch64 Nura/Phosh rootfs is retained. Stock proprietary files
stay in private host storage and are never included in public CI artifacts.

## Measured software result

[Actions run 48766225228](https://github.com/FogboundSloth25/uniLoader-j5prime/actions/runs/48766225228)
at `762604b20451bf39f4ce6f9281ff90a2215eab1d` passed both jobs:

- Android/Bionic ARM32 API26 probe built and validated as ELF32 ARM with
  `/system/bin/linker` and only libc/libdl direct dependencies.
- A real ELF64 AArch64 GLES client used Mesa virpipe through an ELF32 ARM
  virgl worker. Pixel readback was `51,102,153,255`; the ES3.1 compute shader
  returned `0x7570`. Actual client version was ES3.2, renderer
  `virgl (LLVMPIPE (LLVM 23.1.5, 128 bits))`.

Both architectures were run with QEMU user emulation. The worker used software
Mesa, not the stock blob. This proves this mixed-architecture transport works;
it does not prove ES3.1 on the phone, native GPU execution, artifact correction
or Phoc presentation through this backend. The exact rootfs hashes, package
versions, executable hashes and raw logs are retained in the CI artifact.

The installed `7e10d18` kernel config explicitly has `# CONFIG_COMPAT is not set`.
The candidate Nura kernel now requires COMPAT and a native ARM32 boot check;
this candidate has not been installed on the phone.

[Actions run 48766919245](https://github.com/FogboundSloth25/uniLoader-j5prime/actions/runs/48766919245)
at `795f30896ab348436634b049812be8eff32b2225` passed software checks, full Nura
kernel/rootfs assembly and the target-kernel QEMU boot. The boot console contains
`NURA_NATIVE_ARM32_PASS pointer_bits=32`, followed by `NURA_FULL_UI_READY` and
`NURA_GREETER_SETTLED`. This qualifies native AArch32 execution under the target
ARM64 kernel on QEMU Cortex-A53 and the existing ARM64 UI fixture. It does not
qualify kbase, stock Mali, Exynos GPU resources or physical scanout.

[Actions run 48768325475](https://github.com/FogboundSloth25/uniLoader-j5prime/actions/runs/48768325475)
at `92ff2ee640d5b867e60c34834fdcb87b61fcfb19` also built the actual Android/Bionic
ARM32 virgl worker and libepoxy, and reran the mixed-architecture fixture
successfully. This worker uses Bionic directly, so libhybris is not needed on
this candidate path. Its no-GBM Android EGL configuration change is retained
as an exact patch in the artifact. This is compilation evidence only; the
worker has not run against the private stock Mali library.

The private environment was extended with libnativewindow and its transitive
dependencies from the same firmware: 34 stock files, zero missing DT_NEEDED
entries. Open-source worker files are kept alongside, with ELF hashes checked
against the Actions manifest. Native EGL is provided by private aliases to
the stock Mali binary, never by replacing Nura's ARM64 EGL libraries.

## Architecture and acceptance

An ARM64 process cannot load an ARM32 shared object. libhybris bridges Bionic
to another libc within the same architecture; it does not translate bitness.
Wayland supports separate client/compositor architectures, but carries buffers,
not the client's GL calls. Merely changing Phoc to ARM32 would leave ARM64
clients without this blob's GPU acceleration.

The candidate for retaining ARM64 Phoc, Phosh and applications is:

```
ARM64 applications / Phosh / Phoc
  -> ARM64 Mesa virpipe (GLES command encoding)
  -> local Unix vtest socket
  -> ARM32 virglrenderer worker
  -> stock ARM32 Android/Bionic Mali r22p0
  -> compatible ARM64 kbase with ARM32 compat ioctls
  -> Mali-T720
```

This is an unqualified candidate, not a working configuration. Buffer transfer
to the display, Phoc's renderer/allocator contract, synchronization and GLES
capability negotiation still need integration. Readback copies may be needed
initially and have a measurable cost. No fake version overrides or silent CPU
fallback count as GPU acceptance. Android EGL lacks generic DRM/GBM assumptions
made by some virglrenderer/wlroots backends; check actual extensions first.

## Cheapest decisive sequence

1. Recover the private transitive stock dependency closure; validate ELF32 ARM,
   hashes and zero missing DT_NEEDED entries. This establishes static inputs.
2. Build `mali32-probe.c` with NDK27.2.12479018 / ARMv7 API26 using the dedicated
   Actions workflow. No local heavy builds. Artifact `build.json` records the
   toolchain, source and binary identities. An ELF check is not runtime success.
3. Enable and verify `CONFIG_COMPAT=y`, 4K pages and a native ARM32 executable
   under the real ARM64 kernel. QEMU can test only software/ABI plumbing.
4. Port matching kbase, compiling touched units before a full kernel. The pinned
   OEM tree includes r22p0 and UK11.5 compat handling, but uses obsolete Linux MM
   APIs and Samsung-specific power/DVFS infrastructure. Reuse the established
   clock/regulator/thermal protection; do not enable competing Panfrost ownership.
5. `mali32-probe --abi /dev/mali0` checks the native32 kbase version handshake.
   `--load /system/vendor/lib/egl/libGLES_mali.so` checks the real Bionic loader.
   Neither proves rendering. Use the private Android rootfs and its interpreter;
   never place Bionic libc in Nura's library directories.
6. With protected GPU power and temperature verified, execute a bounded
   `--render` probe: actual GLES >=3.1 context, Mali-T720 identity, pixel readback
   and a compute shader/SSBO result. Capture driver job/IRQ/fault evidence too.
   Failure stops compositor integration at the reported stage.
7. Prove ARM32 virgl worker -> ARM64 GLES client, including the actual exposed
   GLES level, shader results and passed shared-memory descriptors. Then test
   ARM64 Phoc/Phosh, touch, login, scrolling, display/cache synchronization and
   repeated boots. A successful ARM32 probe alone does not qualify this bridge.

## Pinned primary references

- [libhybris README](https://github.com/libhybris/libhybris/blob/7079712a42ea2754adf747e70c6cc75764c8596e/README.md)
- [OEM r22p0 UAPI and driver](https://github.com/awab228/OmerKernel/tree/7f38891b4b11370a58c58df8ab9e2f2e08f834d8/drivers/gpu/arm/t72x/r22p0)
- [ARM64 COMPAT Kconfig](https://github.com/torvalds/linux/blob/fe6ff8d5d675c01793b9f051d16055dd4aa75244/arch/arm64/Kconfig)
- [Virgl vtest server](https://gitlab.freedesktop.org/virgl/virglrenderer/-/blob/48bea0935e1aa258b8045825b87d9948fc9f39dd/vtest/vtest_server.c)
- [Virgl EGL backend](https://gitlab.freedesktop.org/virgl/virglrenderer/-/blob/48bea0935e1aa258b8045825b87d9948fc9f39dd/src/vrend/vrend_winsys_egl.c)

The stock G570FXXS4CTJ8 blob advertises ES3.1 statically; that remains unverified
on our kernel until step6 passes. Nothing in this experiment fixes or proves the
cause of the previously observed display artifacts by itself.
