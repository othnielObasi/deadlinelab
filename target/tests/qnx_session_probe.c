#include "dlab_ipc.h"
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/iomsg.h>

struct context { int chid; int failed; };

static void *server(void *arg)
{
    struct context *ctx = arg;
    for (int n = 0; n < 2; ++n) {
        char request[16], reply[100];
        memset(reply, 'A' + n, sizeof reply);
        rcvid_t id = MsgReceive(ctx->chid, request, sizeof request, NULL);
        if (id <= 0) { ctx->failed = 1; return NULL; }
        int rc;
        if (n == 0) {
            rc = MsgReply(id, 0, reply, sizeof reply);
        } else {
            iov_t parts[2];
            SETIOV(&parts[0], reply, 40);
            SETIOV(&parts[1], reply + 40, 60);
            rc = MsgReplyv(id, 0, parts, 2);
        }
        if (rc != 0) { ctx->failed = 1; return NULL; }
    }
    return NULL;
}

int main(void)
{
    if (dlab_rec_init("native-reply-probe") != 1) return 2;
    struct context ctx = {ChannelCreate(0), 0};
    if (ctx.chid < 0) return 3;
    int coid = ConnectAttach(ND_LOCAL_NODE, 0, ctx.chid, _NTO_SIDE_CHANNEL, 0);
    if (coid < 0) return 4;
    pthread_t thread;
    if (pthread_create(&thread, NULL, server, &ctx) != 0) return 5;
    for (int n = 0; n < 2; ++n) {
        char request[] = "request", reply[100];
        memset(reply, 0, sizeof reply);
        if (MsgSend(coid, request, sizeof request, reply, sizeof reply) != 0) return 6;
        for (size_t i = 0; i < sizeof reply; ++i) if (reply[i] != 'A' + n) return 7;
    }
    if (pthread_join(thread, NULL) != 0 || ctx.failed) return 8;
    if (ConnectDetach(coid) != 0 || ChannelDestroy(ctx.chid) != 0) return 9;
    dlab_rec_close();
    puts("native reply bytes delivered correctly");
    return 0;
}
