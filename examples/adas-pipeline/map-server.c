/*
 * map-server - serves two kinds of request on one channel:
 *   MAP_QUERY from the planner: 200 us, on the braking path
 *   TILE      from the hmi:     15 ms, a map tile for the display
 *
 * Usage: map-server [threads]
 *   1 (the default): requests are served one at a time, so a query that arrives
 *     during a tile update waits for it to finish. This is the timing bug.
 *   2: a second thread receives on the same channel. A query that arrives during
 *     a tile update goes to the idle thread, which QNX runs at the planner's
 *     priority, ahead of the tile. This is the fix.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

static int g_chid;

static void *serve(void *unused)
{
    (void)unused;
    adas_realtime("map-server", 20, 1);                 /* shares cpu 1 with the hmi */
    for (;;) {
        adas_msg_t msg;
        rcvid_t rcvid = MsgReceive(g_chid, &msg, sizeof msg, NULL);
        if (rcvid == -1) {
            perror("map-server: MsgReceive");
            exit(EXIT_FAILURE);
        }
        if (adas_housekeeping(rcvid, &msg) == 0) continue;
        switch (msg.type) {
        case ADAS_MAP_QUERY: {
            adas_spin_us(200);
            struct { uint32_t speed_limit_kph, lanes; } road = { 80, 2 };
            uint32_t curvature = 120;
            iov_t reply[2];
            SETIOV(&reply[0], &road, sizeof road);
            SETIOV(&reply[1], &curvature, sizeof curvature);
            MsgReplyv(rcvid, EOK, reply, 2);
            break;
        }
        case ADAS_TILE:
            adas_spin_us(15000);                        /* decode and render a map tile */
            MsgReply(rcvid, EOK, NULL, 0);
            break;
        case ADAS_STOP:
            MsgReply(rcvid, EOK, NULL, 0);
            exit(EXIT_SUCCESS);
        default:
            MsgError(rcvid, ENOSYS);
        }
    }
    return NULL;
}

int main(int argc, char **argv)
{
    int threads = argc > 1 ? atoi(argv[1]) : 1;
    if (threads < 1 || threads > 8) {
        fprintf(stderr, "usage: map-server [threads, 1 to 8]\n");
        return EXIT_FAILURE;
    }
    g_chid = adas_attach("map-server", "adas/map")->chid;
    for (int i = 1; i < threads; i++) {
        pthread_t tid;
        int rc = pthread_create(&tid, NULL, serve, NULL);
        if (rc != 0) {
            fprintf(stderr, "map-server: pthread_create: %s\n", strerror(rc));
            return EXIT_FAILURE;
        }
    }
    serve(NULL);
    return EXIT_SUCCESS;
}
