/*
 * dlab_ipc.h - recording wrappers for QNX message passing.
 *
 * Including this header redirects MsgSend, MsgReceive, MsgReply and
 * MsgSendPulse to recording wrappers, so component code is unchanged.
 * Recording is off until dlab_rec_init() runs with DLAB_RECORD=1 in the
 * environment; while off, each wrapper costs one predictable branch.
 *
 * What is recorded, per call: time (ClockCycles), process and thread,
 * connection or channel, return status, message length, and the first
 * DLAB_PAYLOAD_MAX bytes of the message.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_IPC_H
#define DLAB_IPC_H

#include <stddef.h>
#include <stdint.h>
#include <sys/neutrino.h>

/* Start recording for this process if DLAB_RECORD=1. Creates shared
   memory "/dlab-<component>". Returns 1 if recording, 0 if disabled,
   -1 on error (the component keeps running unrecorded). */
int dlab_rec_init(const char *component);

/* Stop recording and release the ring (it stays readable until the recorder unlinks it). */
void dlab_rec_close(void);

/* Record an application marker, for example the start of a trial. */
void dlab_rec_mark(int64_t code, int64_t value);

/* 1 while recording. */
int dlab_rec_enabled(void);

long    dlab_MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
rcvid_t dlab_MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info);
int     dlab_MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes);
int     dlab_MsgSendPulse(int coid, int priority, int code, long value);   /* QNX 8.0: value is long */

#ifndef DLAB_IPC_NO_REDIRECT
#define MsgSend      dlab_MsgSend
#define MsgReceive   dlab_MsgReceive
#define MsgReply     dlab_MsgReply
#define MsgSendPulse dlab_MsgSendPulse
#endif

#endif /* DLAB_IPC_H */
