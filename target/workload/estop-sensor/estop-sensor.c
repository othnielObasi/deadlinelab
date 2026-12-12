/*
 * estop-sensor - raises an emergency-stop signal every period.
 *
 * Each trial: wake at an absolute time, timestamp the signal with
 * ClockCycles(), and send it to the controller. The controller replies
 * at once, so the sensor never waits on downstream work.
 *
 * Usage: estop-sensor [--trials N] [--period-ms N] [--priority N] [--cpu N]
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    int trials    = DLAB_ARG_RANGE("--trials", "10000", 1, 10000000);
    int period_ms = DLAB_ARG_RANGE("--period-ms", "10", 1, 10000);
    int priority  = DLAB_ARG_RANGE("--priority", "45", 1, 254);
    int cpu       = DLAB_ARG_CPU();

    dlab_setup_or_exit("estop-sensor", priority, cpu);
    dlab_rec_init("estop-sensor");   /* records only when DLAB_RECORD=1 */

    int coid = dlab_connect("controller", 5000);
    if (coid == -1) {
        return EXIT_FAILURE;
    }

    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    dlab_timespec_add_ns(&next, 100u * 1000000u); /* let everything settle */

    for (int trial = 1; trial <= trials; trial++) {
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);

        dlab_msg_t msg;
        memset(&msg, 0, sizeof msg);
        msg.type     = DLAB_MSG_STOP_SIGNAL;
        msg.trial    = (uint32_t)trial;
        msg.t_signal = dlab_now();
        dlab_rec_mark(DLAB_MARK_TRIAL, trial);   /* lets a recording be matched to its trials */

        if (MsgSend(coid, &msg, sizeof msg, NULL, 0) == -1) {
            fprintf(stderr, "estop-sensor: MsgSend failed on trial %d: %s\n", trial, strerror(errno));
            return EXIT_FAILURE;
        }
        dlab_timespec_add_ns(&next, (uint64_t)period_ms * 1000000u);
    }

    dlab_send_shutdown(coid);
    fprintf(stderr, "estop-sensor: sent %d stop signals\n", trials);
    return EXIT_SUCCESS;
}
