/*
 * TEST-ONLY stand-in for <sys/neutrino.h>, so the portable parts of the
 * target code can be built and unit-tested on Linux. Never used for QNX
 * builds. Declarations follow the QNX 8.0 C library reference.
 */
#ifndef DLAB_TEST_STUB_NEUTRINO_H
#define DLAB_TEST_STUB_NEUTRINO_H
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#ifndef EOK
#define EOK 0
#endif
#define _NTO_SIDE_CHANNEL       0x40000000
#define _NTO_CHF_FIXED_PRIORITY 0x0001
#define _NTO_TCTL_RUNMASK       4
typedef long rcvid_t;
struct _msg_info { int nd; int srcnd; pid_t pid; int32_t tid; int32_t chid; int32_t scoid; int32_t coid;
                   int32_t priority; int32_t flags; size_t msglen; size_t srcmsglen; size_t dstmsglen; };
struct _pulse { uint16_t type; uint16_t subtype; int8_t code; uint8_t zero[3]; int32_t value; int32_t scoid; };
uint64_t ClockCycles(void);
int ChannelCreate(unsigned flags);
int ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags);
long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes);
rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info);
int MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes);
int MsgSendPulse(int coid, int priority, int code, int value);
int ThreadCtl(int cmd, void *data);
#endif
