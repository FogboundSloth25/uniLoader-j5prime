// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
static void die(const char *s){perror(s);exit(1);}
static uint64_t number(const char *s){char *e;errno=0;unsigned long long n=strtoull(s,&e,10);if(errno||!*s||*s=='-'||*e||n>INT64_MAX){errno=EINVAL;die("number");}return n;}
static void exact(int fd,void *buf,size_t n,int output){size_t p=0;while(p<n){ssize_t k=output?write(fd,(char*)buf+p,n-p):read(fd,(char*)buf+p,n-p);if(k<0&&errno==EINTR)continue;if(k<=0)die("short stream");p+=(size_t)k;}}
int main(int argc,char **argv){
 if(argc!=5){fprintf(stderr,"usage: programmer read|write /dev/mmcblk... offset length\n");return 2;}
 int wr=!strcmp(argv[1],"write");if(!wr&&strcmp(argv[1],"read"))return 2;
 uint64_t off=number(argv[3]),length=number(argv[4]),size=0;
 int fd=open(argv[2],(wr?O_RDWR:O_RDONLY)|O_CLOEXEC|O_NOFOLLOW);if(fd<0)die("open");
 struct stat st;if(fstat(fd,&st))die("stat");
 if(S_ISBLK(st.st_mode)){if(major(st.st_rdev)!=179){errno=EPERM;die("not MMC");}if(ioctl(fd,BLKGETSIZE64,&size))die("size");}
#ifdef PFM_FILE_FIXTURE
 else if(S_ISREG(st.st_mode))size=(uint64_t)st.st_size;
#endif
 else {errno=EPERM;die("not a block device");}
 if(!length||off>size||length>size-off||off%512||length%512){errno=EINVAL;die("range/alignment");}
 // Device RO state is owned by the authenticated daemon transaction. The
 // programmer never clears RO flags or programs eMMC permanent protection.
 unsigned char buf[65536];uint64_t done=0;
 while(done<length){size_t n=length-done>sizeof buf?sizeof buf:(size_t)(length-done);if(wr)exact(0,buf,n,0);size_t at=0;while(at<n){size_t remaining=n-at;if(remaining>sizeof(buf)-at){errno=EOVERFLOW;die("buffer bounds");}ssize_t k=wr?pwrite(fd,buf+at,remaining,(off_t)(off+done+at)):pread(fd,buf+at,remaining,(off_t)(off+done+at));if(k<0&&errno==EINTR)continue;if(k<=0||(size_t)k>remaining)die("short MMC IO");at+=(size_t)k;}if(!wr)exact(1,buf,n,1);done+=n;}
 if(wr&&fsync(fd))die("flush");if(close(fd))die("close");return 0;
}
