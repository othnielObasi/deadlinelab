/*
 * perception - receives each frame in two parts, replies at once so the camera is
 * free, spends 3 ms finding objects, and sends them to the planner.
 *
 * SPDX-License-Identifier: Apache-2.0
 */
#include "adas.h"

int main(void)
{
    adas_realtime("perception", 45, 0);
    name_attach_t *att = adas_attach("perception", "adas/perception");
    int planner = adas_open("perception", "adas/planner");

    for (;;) {
        /* Header and metadata in two parts that sit next to each other, so a pulse or a
           connect message spread across both still reads as one message. */
        union {
            struct { adas_hdr_t hdr; unsigned char meta[32]; } frame;
            unsigned char raw[sizeof(adas_msg_t)];
        } in;
        iov_t parts[2];
        SETIOV(&parts[0], &in.frame.hdr, sizeof in.frame.hdr);
        SETIOV(&parts[1], in.frame.meta, sizeof in.frame.meta);
        rcvid_t rcvid = MsgReceivev(att->chid, parts, 2, NULL);
        if (rcvid == -1) {
            perror("perception: MsgReceivev");
            return EXIT_FAILURE;
        }
        adas_msg_t msg;
        memcpy(&msg, in.raw, sizeof msg);
        if (adas_housekeeping(rcvid, &msg) == 0) continue;
        MsgReply(rcvid, EOK, NULL, 0);
        if (msg.type == ADAS_STOP) {
            adas_send_or_die("perception", planner, &msg.hdr);
            return EXIT_SUCCESS;
        }
        if (msg.type != ADAS_FRAME) continue;
        adas_spin_us(3000);                             /* object detection */
        adas_hdr_t objects = msg.hdr;
        objects.type = ADAS_OBJECTS;
        adas_send_or_die("perception", planner, &objects);
    }
}
