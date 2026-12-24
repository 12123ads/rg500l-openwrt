// SPDX-License-Identifier: GPL-2.0-only
// Test-only interposer for target CLI and ucode processes in a private mount.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

static int fdpath(int fd,char *value,size_t cap)
{
	char link[48];
	snprintf(link,sizeof(link),"/proc/self/fd/%d",fd);
	ssize_t n=readlink(link,value,cap-1);
	if(n<0 || (size_t)n>=cap-1) return 0;
	value[n]=0;
	return 1;
}
static void emit(const char *out,const char *msg)
{
	if(!out) return;
	int fd=open(out,O_WRONLY|O_CLOEXEC);
	if(fd<0 || write(fd,msg,strlen(msg))!=(ssize_t)strlen(msg)) _exit(90);
	close(fd);
}

int flock(int fd,int operation)
{
	static int (*next)(int,int);
	if(!next) next=dlsym(RTLD_NEXT,"flock");
	char name[2048], msg[80];
	const char *file=getenv("TEST_UCI_TARGET");
	if(operation==LOCK_EX && file && fdpath(fd,name,sizeof(name)) && !strcmp(file,name)) {
		struct stat st;
		if(!fstat(fd,&st)) {
			snprintf(msg,sizeof(msg),"%" PRIuMAX "\n",(uintmax_t)st.st_ino);
			emit(getenv("TEST_UCI_WAIT_FD"),msg);
		}
	}
	return next(fd,operation);
}
int fsync(int fd)
{
	static int (*next)(int), once;
	if(!next) next=dlsym(RTLD_NEXT,"fsync");
	char name[2048], b;
	const char *parent=getenv("TEST_UCI_PARENT"), *fault=getenv("TEST_UCI_FAULT");
	if(!once && parent && fdpath(fd,name,sizeof(name)) && !strncmp(name,parent,strlen(parent)) &&
	   strstr(name,".uci-") && strstr(name,"/.")) {
		once=1;
		if(fault && !strcmp(fault,"sync")) { errno=EIO; return -1; }
		if(getenv("TEST_UCI_SYNC_GO")) {
			emit(getenv("TEST_UCI_SYNC_AT"),"ready\n");
			int p=open(getenv("TEST_UCI_SYNC_GO"),O_RDONLY|O_CLOEXEC);
			if(p<0 || read(p,&b,1)!=1) _exit(91);
			close(p);
		}
	}
	return next(fd);
}
int rename(const char *from,const char *to)
{
	static int (*next)(const char *,const char *);
	if(!next) next=dlsym(RTLD_NEXT,"rename");
	const char *file=getenv("TEST_UCI_TARGET"), *fault=getenv("TEST_UCI_FAULT");
	if(file && fault && !strcmp(fault,"rename") && !strcmp(to,file) && strstr(from,".uci-")) {
		errno=EIO;
		return -1;
	}
	return next(from,to);
}
