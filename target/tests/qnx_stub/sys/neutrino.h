/*
 * TEST-ONLY stand-in for <sys/neutrino.h>, so the portable parts of the
 * target code can be built and unit-tested on Linux. Never used for QNX
 * builds. Declarations and field types match the 64-bit QNX SDP 8.0
 * <sys/neutrino.h>, so a signature that would not compile for QNX does not
 * compile here either.
 */
#ifndef DLAB_TEST_STUB_NEUTRINO_H
#define DLAB_TEST_STUB_NEUTRINO_H
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#include <sys/uio.h>          /* struct iovec, as QNX's iov_t */
#ifndef EOK
#define EOK 0
#endif
#define _NTO_SIDE_CHANNEL       0x40000000
#define _NTO_CHF_FIXED_PRIORITY 0x0001
#define _NTO_TCTL_RUNMASK       4
typedef long rcvid_t;
struct _msg_info { uint32_t nd; uint32_t srcnd; pid_t pid; int32_t tid; int32_t chid; int32_t scoid; int32_t coid;
                   int16_t priority; int16_t flags; int64_t msglen; int64_t srcmsglen; int64_t dstmsglen; };
struct _pulse { uint16_t type; uint16_t subtype; int8_t code; uint8_t zero[3]; union sigval value; int32_t scoid; };
uint64_t ClockCycles(void);
int ChannelCreate(unsigned flags);
int ConnectDetach(int coid);
int ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags);
long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
long MsgSendv(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts);
long MsgSendvs(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes);
long MsgSendsv(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts);
rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info);
rcvid_t MsgReceivev(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info);
int MsgReceivePulse(int chid, void *pulse, size_t bytes, struct _msg_info *info);
int MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes);
int MsgReplyv(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts);
int MsgError(rcvid_t rcvid, int err);
int MsgSendPulse(int coid, int priority, int code, long value);
struct _clockperiod { uint32_t nsec; int32_t fract; };
int ClockPeriod(clockid_t id, const struct _clockperiod *new_period, struct _clockperiod *old_period, int reserved);
int ThreadCtl(int cmd, void *data);
#endif
