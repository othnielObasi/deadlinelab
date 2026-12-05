/*
 * dlab_preload.h - the real kernel-call functions the preload library forwards to.
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_PRELOAD_H
#define DLAB_PRELOAD_H

#include <stddef.h>
#include <sys/neutrino.h>

typedef struct {
    long    (*send)(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
    rcvid_t (*receive)(int chid, void *msg, size_t bytes, struct _msg_info *info);
    int     (*reply)(rcvid_t rcvid, long status, const void *msg, size_t bytes);
    int     (*pulse)(int coid, int priority, int code, long value);
} dlab_real_t;

extern dlab_real_t dlab_real;

#endif /* DLAB_PRELOAD_H */
