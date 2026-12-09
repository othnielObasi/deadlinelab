/*
 * planner - for each set of objects, asks map-server for the road ahead (a
 * blocking query, the reply in parts), plans for 1 ms, and sends the brake command.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

int main(void)
{
    adas_realtime("planner", 45, 0);
    name_attach_t *att = adas_attach("planner", "adas/planner");
    int map = adas_open("planner", "adas/map");
    int brake = adas_open("planner", "adas/brake");

    for (;;) {
        adas_msg_t msg;
        rcvid_t rcvid = MsgReceive(att->chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            perror("planner: MsgReceive");
            return EXIT_FAILURE;
        }
        if (adas_housekeeping(rcvid, &msg) == 0) continue;
        MsgReply(rcvid, EOK, NULL, 0);
        if (msg.type == ADAS_STOP) {
            adas_send_or_die("planner", map, &msg.hdr);
            adas_send_or_die("planner", brake, &msg.hdr);
            return EXIT_SUCCESS;
        }
        if (msg.type != ADAS_OBJECTS) continue;

        adas_hdr_t query = msg.hdr;
        query.type = ADAS_MAP_QUERY;
        struct { uint32_t speed_limit_kph, lanes; } road;
        uint32_t curvature;
        iov_t reply[2];
        SETIOV(&reply[0], &road, sizeof road);
        SETIOV(&reply[1], &curvature, sizeof curvature);
        if (MsgSendsv(map, &query, sizeof query, reply, 2) == -1) {
            fprintf(stderr, "planner: map query for frame %u: %s\n", query.frame, strerror(errno));
            return EXIT_FAILURE;
        }
        adas_spin_us(1000);                             /* path planning */
        adas_hdr_t cmd = msg.hdr;
        cmd.type = ADAS_BRAKE;
        adas_send_or_die("planner", brake, &cmd);
    }
}
