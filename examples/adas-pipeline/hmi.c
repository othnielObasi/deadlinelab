/*
 * hmi - the display: asks map-server for a new map tile every 200 ms, at low priority.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

int main(void)
{
    adas_realtime("hmi", 10, 1);
    int map = adas_open("hmi", "adas/map");
    for (uint32_t tile = 1;; tile++) {
        usleep(200 * 1000);
        adas_hdr_t req = { ADAS_TILE, 0, tile, ClockCycles() };
        if (MsgSend(map, &req, sizeof req, NULL, 0) == -1) {
            return EXIT_SUCCESS;                        /* map-server has gone: the run is over */
        }
    }
}
