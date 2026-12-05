/*
 * TEST-ONLY fake of the QNX kernel calls, for Linux unit tests. MsgSend
 * "succeeds" immediately and records what it was given, so tests can check
 * that the recording wrappers pass calls through unchanged.
 */
#include <errno.h>
#include <string.h>
#include <time.h>
#include <sys/neutrino.h>
#include <sys/syspage.h>
#include "fake_neutrino.h"

struct dlab_stub_qtime dlab_stub_qtime_entry = { 1000000000ull };   /* 1 GHz: cycles are nanoseconds */
struct fake_calls fake;

uint64_t ClockCycles(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
int ChannelCreate(unsigned flags) { (void)flags; return 1; }
int ConnectAttach(uint32_t nd, pid_t pid, int chid, unsigned index, int flags) { (void)nd; (void)pid; (void)chid; (void)index; (void)flags; return 3; }
long MsgSend(int coid, const void *smsg, size_t sbytes, void *rmsg, size_t rbytes)
{
    (void)smsg; (void)rmsg; (void)rbytes;
    fake.sends++; fake.last_coid = coid; fake.last_sbytes = sbytes;
    if (fake.fail_send) { errno = fake.fail_send; return -1; }
    return fake.send_status;
}
rcvid_t MsgReceive(int chid, void *msg, size_t bytes, struct _msg_info *info)
{
    (void)chid;
    size_t n = bytes < fake.receive_len ? bytes : fake.receive_len;
    if (fake.receive_payload && msg) memcpy(msg, fake.receive_payload, n);
    if (info != NULL && fake.receive_rcvid > 0) { memset(info, 0, sizeof *info); info->msglen = n; info->srcmsglen = fake.receive_len; }
    return fake.receive_rcvid;
}
int MsgReply(rcvid_t rcvid, long status, const void *msg, size_t bytes) { (void)msg; (void)bytes; fake.replies++; fake.last_rcvid = rcvid; fake.last_status = status; return 0; }
int MsgSendPulse(int coid, int priority, int code, long value) { (void)coid; (void)priority; (void)code; fake.pulses++; fake.last_pulse_value = value; return 0; }
int ThreadCtl(int cmd, void *data) { (void)cmd; (void)data; return 0; }

/* The clock period, 1 ms as on a default QNX target. QNX 8.0 no longer lets
   ClockPeriod() change it, so neither does the fake. */
int ClockPeriod(clockid_t id, const struct _clockperiod *new_period, struct _clockperiod *old_period, int reserved)
{
    (void)id; (void)reserved;
    if (new_period != NULL) { errno = ENOTSUP; return -1; }
    if (old_period != NULL) { old_period->nsec = 1000000u; old_period->fract = 0; }
    return 0;
}
