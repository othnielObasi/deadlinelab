/*
 * estop-controller - the component under test.
 *
 * On each stop signal it:
 *   1. replies to the sensor immediately,
 *   2. logs the event through the shared log server (a blocking call,
 *      and the source of the priority-inversion scenario),
 *   3. computes the stop command (modelled as CPU work),
 *   4. sends the command to the actuator.
 *
 * With --log-after-stop it does 3 and 4 before 2, so the log call is off the
 * stop's critical path. This is one of the fixes the evidence gate can test
 * (catalogue entry "log-after-stop"); it is off by default.
 *
 * Usage: estop-controller [--priority N] [--cpu N] [--compute-us N] [--log-after-stop]
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"

/* Log one stop signal through the shared log server (a blocking call). */
static void log_event(int log_coid, const dlab_msg_t *signal)
{
    dlab_msg_t log_msg = *signal;
    log_msg.type = DLAB_MSG_LOG;
    if (MsgSend(log_coid, &log_msg, sizeof log_msg, NULL, 0) == -1) {
        /* Keep going: the stop matters more than the log entry. */
        fprintf(stderr, "estop-controller: log call failed on trial %u: %s\n", signal->trial, strerror(errno));
    }
}

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    int priority   = DLAB_ARG_RANGE("--priority", "40", 1, 254);
    int cpu        = DLAB_ARG_CPU();
    int compute_us = DLAB_ARG_RANGE("--compute-us", "300", 0, 1000000);
    int log_after  = dlab_flag(argc, argv, "--log-after-stop");

    dlab_setup_or_exit("estop-controller", priority, cpu);
    if (log_after) {
        fprintf(stderr, "estop-controller: stop command before the log call (--log-after-stop)\n");
    }
    dlab_rec_init("estop-controller");   /* records only when DLAB_RECORD=1 */

    int chid = ChannelCreate(0);
    if (chid == -1 || dlab_publish("controller", chid) == -1) {
        perror("estop-controller: ChannelCreate");
        return EXIT_FAILURE;
    }

    int log_coid      = dlab_connect("log-server", 5000);
    int actuator_coid = dlab_connect("actuator", 5000);
    if (log_coid == -1 || actuator_coid == -1) {
        return EXIT_FAILURE;
    }

    for (;;) {
        dlab_msg_t msg;
        rcvid_t rcvid = MsgReceive(chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            perror("estop-controller: MsgReceive");
            return EXIT_FAILURE;
        }
        if (rcvid == 0) {
            continue; /* pulse: nothing to do in Phase 1 */
        }

        MsgReply(rcvid, EOK, NULL, 0);

        if (msg.type == DLAB_MSG_SHUTDOWN) {
            dlab_send_shutdown(log_coid);
            dlab_send_shutdown(actuator_coid);
            fprintf(stderr, "estop-controller: shutting down\n");
            return EXIT_SUCCESS;
        }
        if (msg.type != DLAB_MSG_STOP_SIGNAL) {
            continue;
        }

        if (!log_after) {
            log_event(log_coid, &msg);
        }

        dlab_spin_us((uint32_t)compute_us);

        dlab_msg_t cmd = msg;
        cmd.type = DLAB_MSG_STOP_CMD;
        if (MsgSend(actuator_coid, &cmd, sizeof cmd, NULL, 0) == -1) {
            /* Without the actuator no trial can be measured: stop loudly, not silently. */
            fprintf(stderr, "estop-controller: stop command failed on trial %u: %s\n", msg.trial, strerror(errno));
            return EXIT_FAILURE;
        }

        if (log_after) {
            log_event(log_coid, &msg);
        }
    }
}
