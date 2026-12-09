/*
 * preload_victim.c - TEST-ONLY: an ordinary program that knows nothing of
 * DeadlineLab. It includes only <sys/neutrino.h> and calls MsgSend, so the
 * host test can check that LD_PRELOAD=libdlab_preload.so records it
 * without a rebuild, and that results and errno pass through unchanged.
 *
 * Usage: preload_victim <messages> [fork]
 *        preload_victim iov <messages>   send each message in two parts with MsgSendv
 *        preload_victim env     print DLAB_RECORD as this program sees it, or "(unset)"
 * SPDX-License-Identifier: Apache-2.0
 */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <sys/wait.h>
#include <unistd.h>

static int send_all(int n, int32_t who)
{
    for (int32_t i = 0; i < n; i++) {
        int32_t msg[2] = { who, i };
        errno = 1234;
        long rc = MsgSend(3, msg, sizeof msg, NULL, 0);
        if (rc != 0 || errno != 1234) {
            fprintf(stderr, "preload_victim: MsgSend returned %ld, errno %d: the wrapper changed what the program sees\n",
                    rc, errno);
            return 1;
        }
    }
    MsgSendPulse(3, 10, 5, 77);
    return 0;
}

static int send_all_iov(int n)
{
    for (int32_t i = 0; i < n; i++) {
        int32_t who = 0;
        struct iovec parts[2] = { { &who, sizeof who }, { &i, sizeof i } };
        errno = 1234;
        long rc = MsgSendv(3, parts, 2, NULL, 0);
        if (rc != 0 || errno != 1234) {
            fprintf(stderr, "preload_victim: MsgSendv returned %ld, errno %d: the wrapper changed what the program sees\n",
                    rc, errno);
            return 1;
        }
    }
    return 0;
}

int main(int argc, char **argv)
{
    if (argc > 2 && strcmp(argv[1], "iov") == 0) {
        return send_all_iov(atoi(argv[2]));
    }
    if (argc > 1 && strcmp(argv[1], "env") == 0) {
        const char *v = getenv("DLAB_RECORD");
        printf("%s\n", v != NULL ? v : "(unset)");
        return 0;
    }
    int n = argc > 1 ? atoi(argv[1]) : 10;
    if (argc > 2 && strcmp(argv[2], "fork") == 0) {
        pid_t child = fork();
        if (child == 0) {
            _exit(send_all(n, 1));
        }
        int status = 0;
        waitpid(child, &status, 0);
        if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) return 1;
    }
    return send_all(n, 0);
}
