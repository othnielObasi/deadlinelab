/* TEST-ONLY: inspect what the fake kernel calls received. */
#ifndef DLAB_FAKE_NEUTRINO_H
#define DLAB_FAKE_NEUTRINO_H
#include <stddef.h>
#include <sys/neutrino.h>
struct fake_calls {
    int sends, replies, pulses, fail_send;
    int last_coid; size_t last_sbytes; long send_status;
    rcvid_t last_rcvid, receive_rcvid; long last_status; long last_pulse_value;
    const void *receive_payload; size_t receive_len;
};
extern struct fake_calls fake;
#endif
