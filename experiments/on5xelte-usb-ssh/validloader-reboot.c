// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <linux/reboot.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

static int allowed(const char *mode)
{
    return !strcmp(mode,"normal") || !strcmp(mode,"recovery") || !strcmp(mode,"download");
}

int main(int argc, char **argv)
{
    if (argc!=2 || !allowed(argv[1])) {
        fputs("Usage: validloader-reboot normal|recovery|download\n",stderr);
        return 2;
    }
    struct stat st;
    if (geteuid()!=0 || stat("/sys/bus/platform/drivers/on5xelte-reboot/reboot-controller",&st)<0) {
        fputs("Qualified on5xelte restart handler is not bound\n",stderr);
        return 1;
    }
    sync();
    fprintf(stderr,"VALIDLOADER_REBOOT mode=%s\n",argv[1]);
    fflush(NULL);
    syscall(SYS_reboot,LINUX_REBOOT_MAGIC1,LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2,argv[1]);
    perror("validloader reboot returned");
    return 1;
}
