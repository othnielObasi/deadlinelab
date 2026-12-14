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

static size_t iov_total(const struct iovec *iov, size_t parts)
{
    size_t n = 0;
    for (size_t i = 0; iov != NULL && i < parts; i++) n += iov[i].iov_len;
    return n;
}
/* One private send for the three multi-part forms: calling MsgSendv from MsgSendvs
   here could be intercepted by the preload library and recorded twice. */
static long fake_send(int coid, size_t sbytes)
{
    fake.sends++; fake.last_coid = coid; fake.last_sbytes = sbytes;
    if (fake.fail_send) { errno = fake.fail_send; return -1; }
    return fake.send_status;
}
long MsgSendv(int coid, const struct iovec *siov, size_t sparts, const struct iovec *riov, size_t rparts)
{
    (void)riov; (void)rparts;
    return fake_send(coid, iov_total(siov, sparts));
}
long MsgSendvs(int coid, const struct iovec *siov, size_t sparts, void *rmsg, size_t rbytes)
{
    (void)rmsg; (void)rbytes;
    return fake_send(coid, iov_total(siov, sparts));
}
long MsgSendsv(int coid, const void *smsg, size_t sbytes, const struct iovec *riov, size_t rparts)
{
    (void)smsg; (void)riov; (void)rparts;
    return fake_send(coid, sbytes);
}
/* Spreads the incoming message over the parts, in order, as the kernel does. */
rcvid_t MsgReceivev(int chid, const struct iovec *iov, size_t parts, struct _msg_info *info)
{
    (void)chid;
    size_t done = 0;
    for (size_t i = 0; fake.receive_payload && i < parts && done < fake.receive_len; i++) {
        size_t take = iov[i].iov_len < fake.receive_len - done ? iov[i].iov_len : fake.receive_len - done;
        memcpy(iov[i].iov_base, (const unsigned char *)fake.receive_payload + done, take);
        done += take;
    }
    if (info != NULL && fake.receive_rcvid > 0) { memset(info, 0, sizeof *info); info->msglen = (int64_t)done; info->srcmsglen = (int64_t)fake.receive_len; }
    return fake.receive_rcvid;
}
int MsgReceivePulse(int chid, void *pulse, size_t bytes, struct _msg_info *info)
{
    (void)chid; (void)info;
    size_t n = bytes < fake.receive_len ? bytes : fake.receive_len;
    if (fake.receive_payload && pulse) memcpy(pulse, fake.receive_payload, n);
    return 0;
}
int MsgReplyv(rcvid_t rcvid, long status, const struct iovec *iov, size_t parts)
{
    (void)iov; (void)parts;
    fake.replies++; fake.last_rcvid = rcvid; fake.last_status = status;
    return 0;
}
int MsgError(rcvid_t rcvid, int err) { fake.replies++; fake.last_rcvid = rcvid; fake.last_status = -err; return 0; }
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

int ConnectDetach(int coid) { return coid < 0 ? -1 : 0; }
int name_open(const char *name, int flags) { (void)flags; return name ? 4 : -1; }
int name_close(int coid) { return ConnectDetach(coid); }
