// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
_Noreturn static void die(const char *s){perror(s);exit(1);}
static uint64_t number(const char *s){char *e;errno=0;unsigned long long n=strtoull(s,&e,10);if(errno||!*s||*s=='-'||*e||n>INT64_MAX){errno=EINVAL;die("number");}return n;}
static void exact(int fd,void *buf,size_t n,int output){size_t p=0;while(p<n){ssize_t k=output?write(fd,(char*)buf+p,n-p):read(fd,(char*)buf+p,n-p);if(k<0&&errno==EINTR)continue;if(k<=0||(size_t)k>n-p)die("short stream");p+=(size_t)k;}}
static void mmc_identity(const char *path,const struct stat *st){
 const char *name=strrchr(path,'/');name=name?name+1:path;
 if(strncmp(path,"/dev/",5)||strncmp(name,"mmcblk0",7)){errno=EPERM;die("MMC path");}
 const char *suffix=name+7;
 if(*suffix && strcmp(suffix,"boot0") && strcmp(suffix,"boot1")){
  if(*suffix++!='p'||*suffix<'1'||*suffix>'9'){errno=EPERM;die("MMC name");}
  for(;*suffix;suffix++)if(*suffix<'0'||*suffix>'9'){errno=EPERM;die("MMC partition");}
 }
 char entry[PATH_MAX],root[PATH_MAX],actual[PATH_MAX],file[PATH_MAX];
 if(!realpath("/sys/class/block/mmcblk0",root)){die("MMC root");}
 if(snprintf(entry,sizeof(entry),"/sys/class/block/%s",name)>=(int)sizeof(entry)||!realpath(entry,actual)){errno=EPERM;die("MMC sysfs");}
 size_t n=strlen(root);
 if(strcmp(actual,root)&&(strncmp(actual,root,n)||actual[n]!='/'||strchr(actual+n+1,'/'))){errno=EPERM;die("MMC lineage");}
 if(snprintf(file,sizeof(file),"%s/dev",entry)>=(int)sizeof(file)){errno=ENAMETOOLONG;die("MMC dev path");}
 FILE *f=fopen(file,"r");unsigned maj,min;if(!f||fscanf(f,"%u:%u",&maj,&min)!=2){errno=EPERM;die("MMC dev identity");}fclose(f);
 if(st->st_rdev!=makedev(maj,min)){errno=EPERM;die("MMC device mismatch");}
 f=fopen("/sys/class/block/mmcblk0/device/type","r");char type[16];if(!f||!fgets(type,sizeof(type),f)||strcmp(type,"MMC\n")){errno=EPERM;die("not eMMC");}fclose(f);
}
int main(int argc,char **argv){
 if(argc!=5){fprintf(stderr,"usage: programmer read|write /dev/mmcblk... offset length\n");return 2;}
 int wr=!strcmp(argv[1],"write");if(!wr&&strcmp(argv[1],"read"))return 2;
 uint64_t off=number(argv[3]),length=number(argv[4]),size=0;
 int fd=open(argv[2],(wr?O_RDWR:O_RDONLY)|O_CLOEXEC|O_NOFOLLOW);if(fd<0)die("open");
 struct stat st;if(fstat(fd,&st))die("stat");
 if(S_ISBLK(st.st_mode)){mmc_identity(argv[2],&st);if(ioctl(fd,BLKGETSIZE64,&size))die("size");}
#ifdef PFM_FILE_FIXTURE
 else if(S_ISREG(st.st_mode))size=(uint64_t)st.st_size;
#endif
 else {errno=EPERM;die("not a block device");}
 if(!length||off>size||length>size-off||off%512||length%512){errno=EINVAL;die("range/alignment");}
 // Device RO state is owned by the authenticated daemon transaction. The
 // programmer never clears RO flags or programs eMMC permanent protection.
 if(lseek(fd,(off_t)off,SEEK_SET)!=(off_t)off)die("seek");
 unsigned char buf[65536];uint64_t done=0;
 while(done<length){
  size_t n=(length-done)>sizeof(buf)?sizeof(buf):(size_t)(length-done);
  if(n==0||n>sizeof(buf)){errno=EOVERFLOW;die("buffer bounds");}
  if(wr){exact(STDIN_FILENO,buf,n,0);exact(fd,buf,n,1);}
  else {exact(fd,buf,n,0);exact(STDOUT_FILENO,buf,n,1);}
  done+=n;
 }
 if(wr&&fsync(fd))die("flush");if(close(fd))die("close");return 0;
}
