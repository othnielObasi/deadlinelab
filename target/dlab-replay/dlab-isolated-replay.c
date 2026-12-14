/* SPDX-License-Identifier: Apache-2.0 */
#define _QNX_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/neutrino.h>
#include <time.h>
#include <unistd.h>

#define MAX_OPERATIONS 64
#define MAX_PAYLOAD 1024
#define SECOND_NS UINT64_C(1000000000)
#define MAX_OFFSET_NS (5 * SECOND_NS)
#define PROTOCOL "DLAB-ECHO-1"

struct operation {
    uint64_t offset;
    size_t length;
    unsigned char data[MAX_PAYLOAD + 1];
};

static struct operation operations[MAX_OPERATIONS];

static int number(const char *token, uint64_t limit, uint64_t *value)
{
    if (!token || !*token || strspn(token, "0123456789") != strlen(token))
        return -1;
    errno = 0;
    uintmax_t parsed = strtoumax(token, NULL, 10);
    if (errno || parsed > limit)
        return -1;
    *value = (uint64_t)parsed;
    return 0;
}

static int nibble(char digit)
{
    if (digit >= '0' && digit <= '9')
        return digit - '0';
    if (digit >= 'a' && digit <= 'f')
        return digit - 'a' + 10;
    return -1;
}

static int read_request(uint64_t *count, uint64_t *policy, uint64_t *priority)
{
    char line[2 * MAX_PAYLOAD + 32], *context;
    if (!fgets(line, sizeof(line), stdin) || !strchr(line, '\n'))
        return -1;
    const char *magic = strtok_r(line, " \n", &context);
    if (!magic || strcmp(magic, PROTOCOL) ||
        number(strtok_r(NULL, " \n", &context), MAX_OPERATIONS, count) || !*count ||
        number(strtok_r(NULL, " \n", &context), INT_MAX, policy) ||
        number(strtok_r(NULL, " \n", &context), INT_MAX, priority) ||
        strtok_r(NULL, " \n", &context))
        return -1;

    uint64_t previous = 0;
    for (size_t i = 0; i < *count; ++i) {
        struct operation *op = &operations[i];
        if (!fgets(line, sizeof(line), stdin) || !strchr(line, '\n') ||
            number(strtok_r(line, " \n", &context), MAX_OFFSET_NS, &op->offset) ||
            op->offset < previous)
            return -1;
        previous = op->offset;
        const char *hex = strtok_r(NULL, " \n", &context);
        if (!hex || strtok_r(NULL, " \n", &context))
            return -1;
        size_t length = strcmp(hex, "-") ? strlen(hex) : 0;
        if (length % 2 || length > 2 * MAX_PAYLOAD)
            return -1;
        op->data[0] = 'D';
        op->length = 1 + length / 2;
        for (size_t j = 0; j < length; j += 2) {
            int hi = nibble(hex[j]), lo = nibble(hex[j + 1]);
            if (hi < 0 || lo < 0)
                return -1;
            op->data[1 + j / 2] = (unsigned char)(16 * hi + lo);
        }
    }
    return getchar() == EOF && feof(stdin) ? 0 : -1;
}

struct stand_in {
    int channel;
    size_t count;
    int failed;
};

static void *echo(void *arg)
{
    struct stand_in *server = arg;
    for (size_t i = 0; i < server->count; ++i) {
        unsigned char data[MAX_PAYLOAD + 1];
        struct _msg_info info;
        uint64_t timeout = 6 * SECOND_NS;
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &timeout, NULL) == -1)
            break;
        rcvid_t rcvid = MsgReceive(server->channel, data, sizeof(data), &info);
        if (rcvid <= 0 || info.pid != getpid() || info.msglen < 1 ||
            (size_t)info.msglen > sizeof(data) || data[0] != 'D')
            break;
        if (MsgReply(rcvid, 0, data, (size_t)info.msglen) == -1)
            break;
        if (i + 1 == server->count)
            return NULL;
    }
    server->failed = 1;
    return NULL;
}

static int monotonic_ns(uint64_t *ns)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0)
        return -1;
    *ns = (uint64_t)now.tv_sec * SECOND_NS + (uint64_t)now.tv_nsec;
    return 0;
}

static int run(int connection, size_t count)
{
    uint64_t start;
    if (monotonic_ns(&start) || puts(PROTOCOL) == EOF)
        return -1;
    start += 10 * 1000 * 1000;
    for (size_t i = 0; i < count; ++i) {
        const struct operation *op = &operations[i];
        uint64_t target = start + op->offset;
        struct timespec deadline = { (time_t)(target / SECOND_NS), (long)(target % SECOND_NS) };
        int error;
        do {
            error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL);
        } while (error == EINTR);
        uint64_t before, after, timeout = 100 * 1000 * 1000;
        unsigned char reply[MAX_PAYLOAD + 1] = {0};
        if (error || monotonic_ns(&before) || before < start ||
            TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &timeout, NULL) == -1)
            return -1;
        long status = MsgSend(connection, op->data, op->length, reply, op->length);
        if (status == -1 || monotonic_ns(&after) || after < before ||
            memcmp(reply, op->data, op->length) != 0)
            return -1;
        if (printf("%zu %" PRIu64 " %" PRIu64 " %ld ", i, before - start, after - before, status) < 0)
            return -1;
        if (op->length == 1 && putchar('-') == EOF)
            return -1;
        for (size_t j = 1; j < op->length; ++j)
            if (printf("%02x", (unsigned)reply[j]) < 0)
                return -1;
        if (putchar('\n') == EOF)
            return -1;
    }
    return fflush(stdout);
}

int dlab_run_stand_ins(int evidence);

int main(int argc, char **argv)
{
    setvbuf(stderr, NULL, _IOLBF, 0);
    if (argc == 2 && strcmp(argv[1], "--private-stand-ins") == 0)
        return dlab_run_stand_ins(0);
    if (argc == 2 && strcmp(argv[1], "--private-stand-ins-evidence") == 0)
        return dlab_run_stand_ins(1);
    uint64_t count, requested_policy, requested_priority;
    if (argc != 2 || strcmp(argv[1], "--private-echo") ||
        read_request(&count, &requested_policy, &requested_priority)) {
        fputs("dlab-isolated-replay: invalid private echo request\n", stderr);
        return 2;
    }
    int policy;
    struct sched_param schedule;
    if (pthread_getschedparam(pthread_self(), &policy, &schedule) ||
        policy != (int)requested_policy || schedule.sched_priority != (int)requested_priority) {
        fputs("dlab-isolated-replay: configured sender scheduling differs from plan\n", stderr);
        return 2;
    }
    struct stand_in server = { .channel = ChannelCreate(_NTO_CHF_PRIVATE), .count = (size_t)count };
    if (server.channel == -1) {
        perror("dlab-isolated-replay: ChannelCreate");
        return 2;
    }
    int connection = ConnectAttach(0, getpid(), server.channel, _NTO_SIDE_CHANNEL, 0);
    if (connection == -1) {
        perror("dlab-isolated-replay: ConnectAttach");
        ChannelDestroy(server.channel);
        return 2;
    }
    pthread_t worker;
    int created = pthread_create(&worker, NULL, echo, &server);
    int result = created ? -1 : run(connection, server.count);
    if (ConnectDetach(connection) == -1)
        result = -1;
    if (result) {
        if (ChannelDestroy(server.channel) == -1)
            return 2;
        if (!created)
            pthread_join(worker, NULL);
    } else if (pthread_join(worker, NULL) || ChannelDestroy(server.channel) == -1 || server.failed) {
        result = -1;
    }
    if (result)
        fputs("dlab-isolated-replay: private echo execution failed\n", stderr);
    return result ? 2 : 0;
}
