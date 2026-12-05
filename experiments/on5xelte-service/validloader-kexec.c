// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/kexec.h>
#include <linux/reboot.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>
static int regular_input(const char *name, off_t maximum)
{
    struct stat st;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size < 1 || st.st_size > maximum) {
        close(fd); errno = EINVAL; return -1;
    }
    return fd;
}
int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "--probe")) {
        FILE *f=fopen("/sys/kernel/kexec_loaded", "r");
        if(!f) {perror("kexec interface");return 1;}
        char b[16];if(!fgets(b,sizeof(b),f)) {fclose(f);return 1;}
        fclose(f);printf("KEXEC_LOADED=%s",b);return 0;
    }
    if (argc == 2 && !strcmp(argv[1], "--execute")) {
        sync();if(reboot(LINUX_REBOOT_CMD_KEXEC)) {perror("kexec execute");return 1;}
        return 1;
    }
    int inspect = argc == 4 && !strcmp(argv[1], "--inspect");
    if (!inspect && (argc != 5 || strcmp(argv[1], "--load"))) {
        fputs("Usage: validloader-kexec --probe | --inspect IMAGE INITRAMFS | --load IMAGE INITRAMFS CMDLINE | --execute\n", stderr);
        return 2;
    }
    size_t length = inspect ? 0 : strlen(argv[4]) + 1;
    if (length > 4096) {fputs("kexec command line too long\n",stderr);return 2;}
    int kernel = regular_input(argv[2], 64 * 1024 * 1024);
    if(kernel<0) {perror("kexec Image");return 1;}
    int initrd = regular_input(argv[3], 128 * 1024 * 1024);
    if(initrd<0) {perror("kexec initramfs");close(kernel);return 1;}
    unsigned char header[64];
    if(pread(kernel,header,sizeof(header),0)!=(ssize_t)sizeof(header) || memcmp(header+56,"ARM\x64",4)) {
        fputs("kexec input is not an AArch64 Image\n",stderr);close(kernel);close(initrd);return 1;
    }
    if (inspect) {close(kernel);close(initrd);puts("KEXEC_INPUTS=PASS; inspected only");return 0;}
#ifdef SYS_kexec_file_load
    long result=syscall(SYS_kexec_file_load,kernel,initrd,length,argv[4],0UL);
    int error=errno;close(kernel);close(initrd);errno=error;
    if(result) {perror("kexec_file_load");return 1;}
    puts("KEXEC_FILE_LOAD=PASS; not executed; running DTB used");return 0;
#else
    close(kernel);close(initrd);fputs("kexec_file_load syscall is unavailable in this build\n",stderr);return 1;
#endif
}
