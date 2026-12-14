/*
 * dlab_preload.h - the real kernel-call functions the preload library forwards to.
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_PRELOAD_H
#define DLAB_PRELOAD_H

#include <stddef.h>
#include <sys/neutrino.h>

typedef struct {
    int (*name_open)(const char *, int);
    int (*name_close)(int);
    int (*attach)(uint32_t, pid_t, int, unsigned, int);
    int (*detach)(int);
    long    (*send)(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
    long    (*sendv)(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts);
    long    (*sendvs)(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes);
    long    (*sendsv)(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts);
    rcvid_t (*receive)(int chid, void *msg, size_t bytes, struct _msg_info *info);
    rcvid_t (*receivev)(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info);
    int     (*receive_pulse)(int chid, void *pulse, size_t bytes, struct _msg_info *info);
    int     (*reply)(rcvid_t rcvid, long status, const void *msg, size_t bytes);
    int     (*replyv)(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts);
    int     (*error)(rcvid_t rcvid, int err);
    int     (*pulse)(int coid, int priority, int code, long value);
    int     (*open)(const char *path, int oflag, ...);
    int     (*openat)(int dirfd, const char *path, int oflag, ...);
} dlab_real_t;

extern dlab_real_t dlab_real;

#endif /* DLAB_PRELOAD_H */
