/*
 * test_ipc.c - the recording wrappers record faithfully and change nothing
 * the caller sees. Runs on Linux against fake kernel calls.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_ipc.h"     /* redirects MsgSend and friends to the wrappers */
#include "dlab_ring.h"
#include "fake_neutrino.h"
#include "check.h"

#include <errno.h>
#include <stdlib.h>
#include <string.h>

static dlab_ring_t *reader(void)
{
    char name[64];
    dlab_ring_name(name, sizeof name, "unit-ipc");
    dlab_ring_t *r = dlab_ring_open_shm(name);
    CHECK(r != NULL);
    return r;
}

static void test_disabled_records_nothing(void)
{
    unsetenv("DLAB_RECORD");
    CHECK(dlab_rec_init("unit-ipc") == 0);
    CHECK(!dlab_rec_enabled());
    char msg[8] = { 0 };
    CHECK(MsgSend(5, msg, sizeof msg, NULL, 0) == 0);
    CHECK(fake.sends == 1);
}

static void test_send_is_recorded_and_passed_through(void)
{
    setenv("DLAB_RECORD", "1", 1);
    setenv("DLAB_RING_SLOTS", "64", 1);
    CHECK(dlab_rec_init("unit-ipc") == 1);
    dlab_ring_t *r = reader();

    unsigned char msg[16];
    for (int i = 0; i < 16; i++) msg[i] = (unsigned char)(0xA0 + i);
    fake.send_status = 7;
    long rc = MsgSend(9, msg, sizeof msg, NULL, 0);
    CHECK(rc == 7);                         /* the caller sees the kernel's result */
    CHECK(fake.last_coid == 9 && fake.last_sbytes == 16);

    dlab_event_t ev;
    CHECK(dlab_ring_pop(r, &ev) == 1);
    CHECK(ev.kind == DLAB_EV_SEND && ev.id == 9 && ev.len == 16 && ev.full_len == 16);
    CHECK(memcmp(ev.payload, msg, 16) == 0);
    uint64_t t_send = ev.t;
    CHECK(dlab_ring_pop(r, &ev) == 1);
    CHECK(ev.kind == DLAB_EV_SEND_DONE && ev.id == 9 && ev.status == 7);
    CHECK(ev.t >= t_send);
    CHECK(ev.seq == 1);
    dlab_ring_close(r);
}

static void test_failed_send_keeps_errno(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    fake.fail_send = ESRCH;
    errno = 0;
    char msg[4] = { 0 };
    CHECK(MsgSend(4, msg, sizeof msg, NULL, 0) == -1);
    CHECK(errno == ESRCH);                  /* recording must not clobber errno */
    fake.fail_send = 0;
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND_DONE && ev.status == -ESRCH && ev.len == 0);
    dlab_ring_close(r);
}

static void test_long_message_is_truncated_but_length_kept(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    unsigned char big[100];
    memset(big, 0x5A, sizeof big);
    fake.send_status = 0;
    MsgSend(2, big, sizeof big, NULL, 0);
    CHECK(dlab_ring_pop(r, &ev) == 1);
    CHECK(ev.len == DLAB_PAYLOAD_MAX && ev.full_len == 100);
    dlab_ring_close(r);
}

static void test_open_is_recorded_with_its_path(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    dlab_rec_open(5, "/dev/can0");
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_OPEN && ev.id == 5);
    CHECK(ev.len == 9 && ev.full_len == 9 && memcmp(ev.payload, "/dev/can0", 9) == 0);
    /* A long path keeps its end, which is what tells devices apart. */
    char lng[80];
    memset(lng, 'a', sizeof lng);
    memcpy(lng + 64, "/dev/sensor-07", 15);                 /* 78 characters and the NUL */
    dlab_rec_open(6, lng);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_OPEN && ev.full_len == 78);
    CHECK(ev.len == DLAB_PAYLOAD_MAX && memcmp(ev.payload + DLAB_PAYLOAD_MAX - 14, "/dev/sensor-07", 14) == 0);
    /* A failed open has no descriptor, so it is not recorded, and errno is left alone. */
    errno = ENOENT;
    dlab_rec_open(-1, "/dev/missing");
    CHECK(dlab_ring_pop(r, &ev) == 0 && errno == ENOENT);
    dlab_ring_close(r);
}

static void test_receive_reply_pulse_and_mark(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    unsigned char incoming[16] = { 1, 2, 3 };
    fake.receive_payload = incoming; fake.receive_len = sizeof incoming; fake.receive_rcvid = 77;
    unsigned char buf[16];
    CHECK(MsgReceive(3, buf, sizeof buf, NULL) == 77);
    CHECK(MsgReply(77, 0, NULL, 0) == 0 && fake.last_rcvid == 77);
    /* Regression: QNX 8.0 declares the pulse value as long. A value that needs
       more than 32 bits must reach the kernel and the recording intact. */
    const long big = 0x123456789L;
    CHECK(MsgSendPulse(6, 20, 5, big) == 0 && fake.last_pulse_value == big);
    dlab_rec_mark(1, 4321);

    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_RECEIVE && ev.id == 3 && ev.status == 77 && ev.payload[2] == 3);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_REPLY && ev.id == 77 && ev.status == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_PULSE && ev.id == 6 && ev.status == 20 && ev.len == 16);
    int32_t code; int64_t value;                           /* payload: int32 code, int32 0, int64 value */
    memcpy(&code, ev.payload, sizeof code);
    memcpy(&value, ev.payload + 8, sizeof value);
    CHECK(code == 5 && value == big);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_MARK && ev.id == 1 && ev.status == 4321);
    dlab_ring_close(r);
}

/* Regression: the recorded length is the message that arrived, not the
   buffer it arrived in, so no stale buffer bytes reach the recording. */
static void test_receive_records_message_length_not_buffer_size(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    unsigned char incoming[6] = { 9, 8, 7, 6, 5, 4 };
    fake.receive_payload = incoming; fake.receive_len = sizeof incoming; fake.receive_rcvid = 12;
    unsigned char buf[40];
    memset(buf, 0xEE, sizeof buf);                         /* stale contents */
    CHECK(MsgReceive(3, buf, sizeof buf, NULL) == 12);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_RECEIVE);
    CHECK(ev.len == 6 && ev.full_len == 6);
    CHECK(ev.payload[0] == 9 && ev.payload[5] == 4);

    struct _msg_info info;                                 /* the caller's own info still works */
    CHECK(MsgReceive(3, buf, sizeof buf, &info) == 12 && info.msglen == 6);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.len == 6);
    dlab_ring_close(r);
}

/* Regression: a pulse received into a buffer smaller than struct _pulse
   must not be copied past the end of that buffer (ASan checks this). */
static void test_pulse_into_small_buffer_is_not_overread(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    unsigned char pulse[sizeof(struct _pulse)] = { 0 };
    fake.receive_payload = pulse; fake.receive_len = sizeof pulse; fake.receive_rcvid = 0;
    unsigned char *small = malloc(4);
    CHECK(small != NULL);
    CHECK(MsgReceive(3, small, 4, NULL) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_RECEIVE && ev.status == 0);
    CHECK(ev.len == 4);
    free(small);
    dlab_ring_close(r);
}

/* Multi-part (iov) calls are recorded as the one message they form, so a deadline
   matches them like any other; replies with MsgReplyv and MsgError are replies. */
static void test_multipart_calls_are_recorded_as_one_message(void)
{
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    while (dlab_ring_pop(r, &ev)) { }
    fake.send_status = 0;

    unsigned char type[4] = { 0x01, 0x20, 0, 0 };          /* message type 0x2001 */
    uint32_t frame = 4242;
    unsigned char body[60];
    memset(body, 7, sizeof body);
    struct iovec siov[3] = { { type, sizeof type }, { &frame, sizeof frame }, { body, sizeof body } };
    CHECK(MsgSendv(5, siov, 3, NULL, 0) == 0);
    CHECK(fake.last_sbytes == 68);                          /* passed through unchanged */
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND && ev.id == 5);
    CHECK(ev.full_len == 68 && ev.len == DLAB_PAYLOAD_MAX);
    uint32_t seen;
    memcpy(&seen, ev.payload + 4, sizeof seen);
    CHECK(ev.payload[0] == 0x01 && ev.payload[1] == 0x20 && seen == 4242 && ev.payload[8] == 7);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND_DONE && ev.status == 0);

    unsigned char flat[6] = { 0x03, 0x20, 0, 0, 9, 9 };
    struct iovec one[1] = { { type, sizeof type } };
    CHECK(MsgSendsv(6, flat, sizeof flat, one, 1) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND && ev.full_len == 6 && ev.payload[0] == 0x03);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND_DONE && ev.full_len == 4);
    CHECK(MsgSendvs(7, siov, 2, flat, sizeof flat) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND && ev.full_len == 8);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_SEND_DONE);

    unsigned char incoming[12];
    for (int i = 0; i < 12; i++) incoming[i] = (unsigned char)(0x30 + i);
    fake.receive_payload = incoming; fake.receive_len = sizeof incoming; fake.receive_rcvid = 33;
    unsigned char p1[5], p2[20];
    struct iovec riov[2] = { { p1, sizeof p1 }, { p2, sizeof p2 } };
    CHECK(MsgReceivev(3, riov, 2, NULL) == 33);
    CHECK(p1[4] == 0x34 && p2[0] == 0x35);                  /* the caller's parts are filled as usual */
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_RECEIVE && ev.status == 33);
    CHECK(ev.len == 12 && ev.full_len == 12 && memcmp(ev.payload, incoming, 12) == 0);

    struct iovec reply[2] = { { type, sizeof type }, { &frame, sizeof frame } };
    CHECK(MsgReplyv(33, 0, reply, 2) == 0 && fake.last_rcvid == 33);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_REPLY && ev.id == 33 && ev.full_len == 8);
    CHECK(MsgError(34, EINVAL) == 0 && fake.last_status == -EINVAL);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_REPLY && ev.id == 34 && ev.status == -EINVAL);

    unsigned char pulse[sizeof(struct _pulse)];
    memset(pulse, 0x5A, sizeof pulse);
    fake.receive_payload = pulse; fake.receive_len = sizeof pulse;
    struct _pulse got;
    CHECK(MsgReceivePulse(3, &got, sizeof got, NULL) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_RECEIVE && ev.status == 0 && ev.len == sizeof(struct _pulse));
    CHECK(dlab_ring_pop(r, &ev) == 0);                      /* nothing else was recorded */
    fake.receive_payload = NULL; fake.receive_len = 0; fake.receive_rcvid = 0;   /* no pointers to this stack */
    dlab_ring_close(r);
}

static void test_close_stops_recording(void)
{
    dlab_rec_close();
    CHECK(!dlab_rec_enabled());
    char msg[4] = { 0 };
    CHECK(MsgSend(1, msg, sizeof msg, NULL, 0) == 0);   /* still works, just unrecorded */
    char name[64];
    dlab_ring_name(name, sizeof name, "unit-ipc");
    dlab_ring_unlink(name);
}

static void test_extended_capture(void)
{
    setenv("DLAB_CAPTURE", "256", 1);
    CHECK(dlab_rec_init("unit-ipc") == 1);
    dlab_ring_t *r = reader();
    unsigned char msg[300];
    memset(msg, 0x5a, sizeof msg);
    dlab_event_t ev;
    MsgSend(2, msg, 200, NULL, 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.len == 200 && ev.full_len == 200);
    CHECK(memcmp(ev.payload, msg, 200) == 0 && ev.sender_priority >= 0);
    CHECK(dlab_ring_pop(r, &ev) == 1);
    MsgSend(2, msg, sizeof msg, NULL, 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.len == 256 && ev.full_len == 300);
    CHECK(dlab_ring_pop(r, &ev) == 1); /* send_done */
    CHECK(MsgReply(9, 0, msg, 200) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_REPLY && ev.len == 200 && ev.full_len == 200);
    CHECK(memcmp(ev.payload, msg, 200) == 0);
    struct iovec parts[2] = {{msg, 120}, {msg + 120, 180}};
    CHECK(MsgReplyv(9, 0, parts, 2) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_REPLY && ev.len == 256 && ev.full_len == 300);
    CHECK(memcmp(ev.payload, msg, 256) == 0);
    dlab_ring_close(r);
    test_close_stops_recording();
    setenv("DLAB_CAPTURE", "1025", 1);
    CHECK(dlab_rec_init("unit-ipc") == -1);
    unsetenv("DLAB_CAPTURE");
}

static void test_connection_lifecycle(void)
{
    CHECK(dlab_rec_init("unit-ipc") == 1);
    dlab_ring_t *r = reader();
    dlab_event_t ev;
    CHECK(name_open("service", 0) == 4);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_NAME_OPEN && ev.id == 4 && ev.len == 7);
    CHECK(memcmp(ev.payload, "service", 7) == 0);
    CHECK(name_close(4) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_DETACH && ev.id == 4);
    CHECK(ConnectAttach(1,2,3,4,5) == 3);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_ATTACH && ev.len == 20 && ev.payload[8] == 3);
    CHECK(ConnectDetach(3) == 0);
    CHECK(dlab_ring_pop(r, &ev) == 1 && ev.kind == DLAB_EV_DETACH);
    CHECK(ConnectDetach(-1) == -1);
    CHECK(dlab_ring_pop(r, &ev) == 0);
    dlab_ring_close(r);
    test_close_stops_recording();
}

int main(void)
{
    RUN(test_disabled_records_nothing);
    RUN(test_send_is_recorded_and_passed_through);
    RUN(test_failed_send_keeps_errno);
    RUN(test_long_message_is_truncated_but_length_kept);
    RUN(test_open_is_recorded_with_its_path);
    RUN(test_receive_reply_pulse_and_mark);
    RUN(test_receive_records_message_length_not_buffer_size);
    RUN(test_pulse_into_small_buffer_is_not_overread);
    RUN(test_multipart_calls_are_recorded_as_one_message);
    RUN(test_close_stops_recording);
    RUN(test_extended_capture);
    RUN(test_connection_lifecycle);
    return report();
}
