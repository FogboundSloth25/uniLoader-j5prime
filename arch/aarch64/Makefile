# SPDX-License-Identifier: GPL-2.0
#
# Copyright (c) 2025 Ivaylo Ivanov <ivo.ivanov.ivanov1@gmail.com>

obj-$(CONFIG_POSITION_INDEPENDENT) += aarch64/reloc.o
obj-y += aarch64/start.o aarch64/memcpy.o
obj-$(CONFIG_EMBED_LINUX) += aarch64/load-kernel.o
obj-$(CONFIG_ARM64_HANDOFF_CACHE) += aarch64/cache.o
obj-$(CONFIG_ARM64_HANDOFF_TRACE) += aarch64/trace.o aarch64/trace-vectors.o
