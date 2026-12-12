/*
 * log-server - a shared, low-priority service the controller calls.
 *
 * By default QNX servers inherit the priority of the client they are
 * serving (client-driven priority), which prevents priority inversion.
 * With --fixed-priority the channel is created with
 * _NTO_CHF_FIXED_PRIORITY, so the server keeps its own low priority
 * while serving the high-priority controller. A mid-priority CPU hog
 * can then pre-empt it and delay the stop command: a classic
 * priority inversion.
 *
 * Usage: log-server [--priority N] [--cpu N] [--work-us N] [--fixed-priority]
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    int priority = DLAB_ARG_RANGE("--priority", "10", 1, 254);
    int cpu      = DLAB_ARG_CPU();
    int work_us  = DLAB_ARG_RANGE("--work-us", "200", 0, 1000000);
    int fixed    = dlab_flag(argc, argv, "--fixed-priority");

    dlab_setup_or_exit("log-server", priority, cpu);
    dlab_rec_init("log-server");   /* records only when DLAB_RECORD=1 */

    unsigned flags = fixed ? _NTO_CHF_FIXED_PRIORITY : 0;
    int chid = ChannelCreate(flags);
    if (chid == -1 || dlab_publish("log-server", chid) == -1) {
        perror("log-server: ChannelCreate");
        return EXIT_FAILURE;
    }
    fprintf(stderr, "log-server: priority %d, %s, %d us per log call\n",
            priority, fixed ? "FIXED priority (inversion possible)" : "client-driven priority", work_us);

    unsigned long served = 0;
    for (;;) {
        dlab_msg_t msg;
        rcvid_t rcvid = MsgReceive(chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            perror("log-server: MsgReceive");
            return EXIT_FAILURE;
        }
        if (rcvid == 0) {
            continue;
        }
        if (msg.type == DLAB_MSG_SHUTDOWN) {
            MsgReply(rcvid, EOK, NULL, 0);
            fprintf(stderr, "log-server: served %lu log calls\n", served);
            return EXIT_SUCCESS;
        }
        dlab_spin_us((uint32_t)work_us); /* format and write the log entry */
        served++;
        MsgReply(rcvid, EOK, NULL, 0);
    }
}
