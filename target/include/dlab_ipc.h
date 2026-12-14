/*
 * dlab_ipc.h - recording wrappers for QNX message passing.
 *
 * Including this header redirects the QNX message-passing calls to
 * recording wrappers, so component code is unchanged: MsgSend and its
 * multi-part forms (MsgSendv, MsgSendvs, MsgSendsv), MsgReceive,
 * MsgReceivev, MsgReceivePulse, MsgReply, MsgReplyv, MsgError and
 * MsgSendPulse. Recording is off until dlab_rec_init() runs with
 * DLAB_RECORD=1 in the environment; while off, each wrapper costs one
 * predictable branch.
 *
 * What is recorded, per call: time (ClockCycles), process and thread,
 * connection or channel, return status, message length, and the first
 * DLAB_PAYLOAD_MAX bytes of the message. A multi-part (iov) message is
 * recorded as the single message it forms: its parts' bytes in order and
 * their total length, so a deadline can match it like any other.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#ifndef DLAB_IPC_H
#define DLAB_IPC_H

#include <stddef.h>
#include <stdint.h>
#include <sys/neutrino.h>
#include <sys/dispatch.h>
int dlab_name_open(const char *name, int flags);
int dlab_name_close(int coid);
int dlab_ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags);
int dlab_ConnectDetach(int coid);

/* Start recording for this process if DLAB_RECORD=1. Creates shared
   memory "/dlab-<component>". Returns 1 if recording, 0 if disabled,
   -1 on error (the component keeps running unrecorded). */
int dlab_rec_init(const char *component);

/* Stop recording and release the ring (it stays readable until the recorder unlinks it). */
void dlab_rec_close(void);

/* Record an application marker, for example the start of a trial. */
void dlab_rec_mark(int64_t code, int64_t value);

/* Record that `fd` was opened on `path`, so the messages sent on it (read, write, devctl:
   QNX's C library sends these with MsgSend) can be named by their device. The preload
   library calls this from open() and openat(). Paths longer than 48 bytes keep their end. */
void dlab_rec_open(int fd, const char *path);

/* 1 while recording. */
int dlab_rec_enabled(void);

/* Signatures as in the QNX SDP 8.0 <sys/neutrino.h>. */
long    dlab_MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
long    dlab_MsgSendv(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts);
long    dlab_MsgSendvs(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes);
long    dlab_MsgSendsv(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts);
rcvid_t dlab_MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info);
rcvid_t dlab_MsgReceivev(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info);
int     dlab_MsgReceivePulse(int chid, void *pulse, size_t bytes, struct _msg_info *info);
int     dlab_MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes);
int     dlab_MsgReplyv(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts);
int     dlab_MsgError(rcvid_t rcvid, int err);
int     dlab_MsgSendPulse(int coid, int priority, int code, long value);   /* QNX 8.0: value is long */

#ifndef DLAB_IPC_NO_REDIRECT
#define name_open dlab_name_open
#define name_close dlab_name_close
#define ConnectAttach dlab_ConnectAttach
#define ConnectDetach dlab_ConnectDetach
#define MsgSend         dlab_MsgSend
#define MsgSendv        dlab_MsgSendv
#define MsgSendvs       dlab_MsgSendvs
#define MsgSendsv       dlab_MsgSendsv
#define MsgReceive      dlab_MsgReceive
#define MsgReceivev     dlab_MsgReceivev
#define MsgReceivePulse dlab_MsgReceivePulse
#define MsgReply        dlab_MsgReply
#define MsgReplyv       dlab_MsgReplyv
#define MsgError        dlab_MsgError
#define MsgSendPulse    dlab_MsgSendPulse
#endif

#endif /* DLAB_IPC_H */
