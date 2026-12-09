/*
 * brake-ecu - receives brake commands and times each one from its frame's capture,
 * against a 10 ms budget. Its own count is the ground truth that DeadlineLab's
 * measurement, made from outside, is checked against.
 *
 * Usage: brake-ecu [budget_us] [summary_file]
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

int main(int argc, char **argv)
{
    double budget_us = argc > 1 ? atof(argv[1]) : 10000.0;
    const char *summary = argc > 2 ? argv[2] : NULL;
    adas_realtime("brake-ecu", 50, 0);
    name_attach_t *att = adas_attach("brake-ecu", "adas/brake");
    double cps = (double)adas_cps();
    unsigned frames = 0, late = 0;
    double worst = 0.0;

    for (;;) {
        adas_msg_t msg;
        rcvid_t rcvid = MsgReceive(att->chid, &msg, sizeof msg, NULL);
        uint64_t now = ClockCycles();
        if (rcvid == -1) {
            perror("brake-ecu: MsgReceive");
            return EXIT_FAILURE;
        }
        if (adas_housekeeping(rcvid, &msg) == 0) continue;
        MsgReply(rcvid, EOK, NULL, 0);
        if (msg.type == ADAS_STOP) break;
        if (msg.type != ADAS_BRAKE) continue;
        double us = (double)(now - msg.hdr.t_capture) * 1e6 / cps;
        frames++;
        if (us > budget_us) late++;
        if (us > worst) worst = us;
    }
    char line[160];
    snprintf(line, sizeof line, "brake-ecu: %u frames, %u over %.0f us, worst %.1f us\n", frames, late, budget_us, worst);
    fputs(line, stderr);
    if (summary != NULL) {
        FILE *f = fopen(summary, "w");
        if (f == NULL || fputs(line, f) == EOF || fclose(f) != 0) {
            fprintf(stderr, "brake-ecu: cannot write %s\n", summary);
            return EXIT_FAILURE;
        }
    }
    return EXIT_SUCCESS;
}
