/*
 * estop-actuator - receives stop commands and acts as the deadline monitor.
 *
 * Response time = arrival here minus the sensor's signal timestamp, both
 * from ClockCycles(). Results are held in memory during the run, so
 * no file I/O happens on the timed path, and written as JSON lines at
 * shutdown.
 *
 * Usage: estop-actuator [--priority N] [--cpu N] [--deadline-us N]
 *                       [--max-trials N] [--out PATH] [--label TEXT]
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_common.h"

typedef struct {
    uint32_t trial;
    uint64_t t_signal;
    uint64_t t_arrive;
} trial_record_t;

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);   /* whole lines: QNX writes unbuffered stderr in pieces */
    int priority        = DLAB_ARG_RANGE("--priority", "40", 1, 254);
    int cpu             = DLAB_ARG_CPU();
    int deadline_us     = DLAB_ARG_RANGE("--deadline-us", "5000", 1, 100000000);
    int max_trials      = DLAB_ARG_RANGE("--max-trials", "200000", 1, 10000000);
    const char *outpath = dlab_arg(argc, argv, "--out", DLAB_DIR "/results.jsonl");
    const char *label   = dlab_arg(argc, argv, "--label", "unlabelled");

    dlab_setup_or_exit("estop-actuator", priority, cpu);
    dlab_rec_init("estop-actuator");   /* records only when DLAB_RECORD=1 */

    trial_record_t *records = calloc((size_t)max_trials, sizeof *records);
    if (records == NULL) {
        fprintf(stderr, "estop-actuator: out of memory\n");
        return EXIT_FAILURE;
    }

    int chid = ChannelCreate(0);
    if (chid == -1 || dlab_publish("actuator", chid) == -1) {
        perror("estop-actuator: ChannelCreate");
        return EXIT_FAILURE;
    }

    int count = 0, discarded = 0;
    for (;;) {
        dlab_msg_t msg;
        rcvid_t rcvid = MsgReceive(chid, &msg, sizeof msg, NULL);
        uint64_t t_arrive = dlab_now();
        if (rcvid == -1) {
            perror("estop-actuator: MsgReceive");
            return EXIT_FAILURE;
        }
        if (rcvid == 0) {
            continue;
        }
        MsgReply(rcvid, EOK, NULL, 0);

        if (msg.type == DLAB_MSG_SHUTDOWN) {
            break;
        }
        if (msg.type == DLAB_MSG_STOP_CMD) {
            if (count < max_trials) {
                records[count].trial    = msg.trial;
                records[count].t_signal = msg.t_signal;
                records[count].t_arrive = t_arrive;
                count++;
            } else {
                discarded++;   /* reported below: results must never be silently short */
            }
        }
    }

    FILE *out = fopen(outpath, "w");
    if (out == NULL) {
        fprintf(stderr, "estop-actuator: cannot write %s: %s\n", outpath, strerror(errno));
        return EXIT_FAILURE;
    }

    fputs("{\"meta\":{\"label\":", out);
    dlab_json_str(out, label);
    fprintf(out, ",\"deadline_us\":%d,\"cycles_per_sec\":%" PRIu64 ",\"discarded\":%d,\"source\":\"" DLAB_SOURCE "\"}}\n",
            deadline_us, dlab_cycles_per_sec(), discarded);

    int misses = 0;
    for (int i = 0; i < count; i++) {
        double response_us = dlab_cycles_to_us(records[i].t_arrive - records[i].t_signal);
        int miss = response_us > (double)deadline_us;
        misses += miss;
        fprintf(out,
                "{\"trial\":%u,\"t_signal\":%" PRIu64 ",\"t_arrive\":%" PRIu64
                ",\"response_us\":%.1f,\"miss\":%s}\n",
                records[i].trial, records[i].t_signal, records[i].t_arrive,
                response_us, miss ? "true" : "false");
    }
    int write_failed = dlab_close_output(out, "estop-actuator", outpath) != 0;

    fprintf(stderr, "estop-actuator: %d trials, %d deadline misses (deadline %d us) -> %s\n",
            count, misses, deadline_us, outpath);
    if (discarded > 0) {
        fprintf(stderr, "estop-actuator: WARNING: %d stop commands arrived after --max-trials %d and were not kept\n",
                discarded, max_trials);
    }
    free(records);
    return write_failed ? EXIT_FAILURE : EXIT_SUCCESS;
}
