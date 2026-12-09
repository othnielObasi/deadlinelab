/*
 * camera - captures a frame every PERIOD and sends it, in two parts (header and
 * metadata), to perception. After FRAMES frames it sends STOP down the pipeline.
 *
 * Usage: camera [frames] [period_us]        defaults: 900 frames, 33333 us (30 fps)
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

int main(int argc, char **argv)
{
    int frames = argc > 1 ? atoi(argv[1]) : 900;
    long period_us = argc > 2 ? atol(argv[2]) : 33333;
    adas_realtime("camera", 50, 0);
    int coid = adas_open("camera", "adas/perception");

    struct { uint32_t exposure_us, gain, width, height; uint8_t reserved[16]; } meta = { 8000, 4, 1920, 1080, { 0 } };
    struct timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    for (int i = 1; i <= frames; i++) {
        next.tv_nsec += period_us * 1000;
        while (next.tv_nsec >= 1000000000) { next.tv_nsec -= 1000000000; next.tv_sec++; }
        clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, NULL);
        adas_hdr_t hdr = { ADAS_FRAME, 0, (uint32_t)i, ClockCycles() };
        iov_t parts[2];
        SETIOV(&parts[0], &hdr, sizeof hdr);
        SETIOV(&parts[1], &meta, sizeof meta);
        if (MsgSendv(coid, parts, 2, NULL, 0) == -1) {
            fprintf(stderr, "camera: frame %d: %s\n", i, strerror(errno));
            return EXIT_FAILURE;
        }
    }
    adas_hdr_t stop = { ADAS_STOP, 0, 0, 0 };
    adas_send_or_die("camera", coid, &stop);
    fprintf(stderr, "camera: %d frames sent\n", frames);
    return EXIT_SUCCESS;
}
