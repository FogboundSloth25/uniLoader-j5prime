obj-y := main.o
ifdef CONFIG_EMBED_LINUX
obj-y += boot.o
obj-$(CONFIG_LIBFDT) += boot-fdt.o
endif

obj-$(CONFIG_ARM64_BOOT_TIMING) += boot-timing.o
