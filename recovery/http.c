// SPDX-License-Identifier: GPL-2.0+
#include "rescue.h"
#include <arpa/inet.h>
#include <ctype.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>

static unsigned char *staged;
static char commit[64];
static size_t bytes;
static time_t expiry;
static bool complete;

static void discard(void)
{
	free(staged);
	staged = NULL;
	commit[0] = 0;
}

static bool send_all(int fd, const char *p, size_t len)
{
	while (len) {
		ssize_t n = write(fd, p, len);
		if (n <= 0)
			return false;
		p += n;
		len -= n;
	}
	return true;
}

static void reply(int fd, int status, const char *msg)
{
	char head[512];
	size_t n = strlen(msg);
	int len = snprintf(head, sizeof(head),
		"HTTP/1.1 %d %s\r\nContent-Type: %s; charset=utf-8\r\n"
		"Content-Length: %zu\r\nCache-Control: no-store\r\nConnection: close\r\n"
		"X-Frame-Options: DENY\r\nX-Content-Type-Options: nosniff\r\n"
		"Content-Security-Policy: default-src 'none'; connect-src 'self'; "
		"script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'\r\n\r\n",
		status, status == 200 ? "OK" : "Error", msg[0] == '<' ? "text/html" : "text/plain", n);
	if (send_all(fd, head, len))
		send_all(fd, msg, n);
}

static time_t now(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec;
}

static bool host_ok(const char *host, bool sim)
{
	if (!sim)
		return !strcmp(host, "192.168.1.1") || !strcmp(host, "192.168.1.1:80");
	return !strncmp(host, "127.0.0.1:", 10) && host[10] && strspn(host+10, "0123456789") == strlen(host+10);
}

static void upload(int fd, size_t len)
{
	discard();
	if (len > MAX_BODY || len < PREFIX + HEADER + SIGLEN + ERASE * 3)
		return reply(fd, 413, "文件大小不符合 RG500L 升级包格式");
	unsigned char *buf = malloc(len);
	if (!buf)
		return reply(fd, 503, "内存不足");
	time_t limit = now() + 180;
	for (size_t i = 0; i < len;) {
		ssize_t got = read(fd, buf + i, len - i);
		if (got <= 0 || now() > limit) {
			free(buf);
			return reply(fd, 400, "上传未完成");
		}
		i += got;
	}
	if (!validate(buf, len)) {
		free(buf);
		return reply(fd, 422, "签名、机型或格式不匹配，未写入");
	}
	/* Bind confirmation to the image's MTK RSA-PSS signature. */
	strcpy(commit, "/write/");
	for (int i = 0; i < 16; i++)
		sprintf(commit+7+i*2, "%02x", buf[PREFIX+HEADER+SIGLEN-64+i]);
	staged = buf;
	bytes = len;
	expiry = now() + 120;
	reply(fd, 200, commit);
}

static void request(int fd, bool sim)
{
	char hdr[4096] = {0};
	size_t n = 0;
	while (n < 4 || memcmp(hdr+n-4, "\r\n\r\n", 4)) {
		if (n >= sizeof(hdr)-1 || read(fd, hdr+n, 1) != 1 || !hdr[n])
			return;
		n++;
	}
	char *line = strstr(hdr, "\r\n");
	*line = 0;
	char method[8], path[96], extra;
	int used = 0;
	if (sscanf(hdr, "%7s %95s HTTP/1.1%n%c", method, path, &used, &extra) != 2 || !used)
		return reply(fd, 400, "请求格式错误");
	bool allowed = false, host = false, length = false;
	unsigned long count = 0;
	for (char *p = line+2; *p != '\r';) {
		line = strstr(p, "\r\n");
		if (!line)
			return;
		*line = 0;
		char *v = strchr(p, ':');
		if (!v || v == p || strcspn(p, " \t") < (size_t)(v-p))
			return reply(fd, 400, "无效请求头");
		*v++ = 0;
		while (*v == ' ' || *v == '\t')
			v++;
		if (!strcasecmp(p, "Content-Length")) {
			if (length || !*v || strspn(v, "0123456789") != strlen(v))
				return reply(fd, 400, "长度错误");
			length = true;
			count = strtoul(v, NULL, 10);
		} else if (!strcasecmp(p, "Host")) {
			if (host || !host_ok(v, sim))
				return reply(fd, 403, "请直接使用救援 IP");
			host = true;
		} else if (!strcasecmp(p, "X-RG500L")) {
			allowed = !strcmp(v, "1");
		} else if (!strcasecmp(p, "Transfer-Encoding") || !strcasecmp(p, "Expect")) {
			return reply(fd, 400, "请使用救援页面上传");
		}
		p = line+2;
	}
	if (!host)
		return reply(fd, 400, "缺少 Host");
	if (!strcmp(method, "GET") && !count) {
		if (!strcmp(path, "/")) {
			static char page[16384];
			int in = open("/index.html", O_RDONLY);
			if (in < 0 || read(in, page, sizeof(page)-1) <= 0)
				return reply(fd, 500, "页面不可用");
			close(in);
			return reply(fd, 200, page);
		}
		if (!strcmp(path, "/status")) {
			if (!safe_layout())
				return reply(fd, 409, "启动槽或分区布局不匹配，写入已锁定");
			return reply(fd, 200, complete ? "done" : (sim ? "qemu" : "board"));
		}
		return reply(fd, 404, "无此页面");
	}
	if (strcmp(method, "POST") || !allowed || !length)
		return reply(fd, 403, "请使用救援页面");
	if (!safe_layout())
		return reply(fd, 409, "分区检查未通过");
	if (complete && !strcmp(path, "/reboot") && !count) {
		reply(fd, 200, "即将重启");
		shutdown(fd, SHUT_WR);
		sleep(2);
		reboot(RB_AUTOBOOT);
		return;
	}
	if (complete)
		return reply(fd, 409, "写入已完成，等待重启");
	if (!strcmp(path, "/upload"))
		return upload(fd, count);
	if (!staged || count || strcmp(path, commit) || now() > expiry)
		return reply(fd, 409, "确认已失效，请重新上传");
	complete = flash_image(staged, bytes);
	discard();
	reply(fd, complete ? 200 : 500, complete ? "A 槽根文件系统和签名均已回读校验" :
		"写入或回读失败。请保持供电，检查串口日志，重新上传。");
}

void serve(const char *ip, bool sim)
{
	int sock = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
	struct sockaddr_in addr = { .sin_family = AF_INET, .sin_port = htons(80), .sin_addr.s_addr = inet_addr(ip) };
	if (sock < 0 || bind(sock, (void *)&addr, sizeof(addr)) || listen(sock, 4))
		return;
	printf("RG500L: http://%s/ %s\n", ip, safe_layout() ? "ready" : "locked");
	for (;;) {
		int fd = accept4(sock, NULL, NULL, SOCK_CLOEXEC);
		if (fd < 0)
			continue;
		struct timeval tv = { .tv_sec = 5 };
		setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
		setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
		request(fd, sim);
		close(fd);
	}
}
