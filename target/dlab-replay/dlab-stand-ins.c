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

#define PEERS 8
#define OPERATIONS 64
#define RULES 64
#define PAYLOAD 1024
#define SECOND UINT64_C(1000000000)
#define PROTOCOL "DLAB-STAND-IN-1"

struct bytes { size_t size; unsigned char data[PAYLOAD]; };
struct reply { uint32_t state; struct bytes request, response; int valid; };
struct rule { size_t service; uint32_t state, next; int status; struct bytes request, response; };
struct operation {
    size_t sender, service;
    uint64_t offset, actual, duration;
    long status;
    struct bytes request;
    struct reply reply;
};
struct sender { int policy, priority, coids[PEERS], failed; pthread_t thread; };
struct service { uint32_t state; int channel, failed; size_t count, index; pthread_t thread; };

static struct sender senders[PEERS];
static struct service services[PEERS];
static struct rule rules[RULES];
static struct operation operations[OPERATIONS];
static size_t sender_count, service_count, operation_count, rule_count;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t ready = PTHREAD_COND_INITIALIZER;
static size_t ready_count;
static int released, cancelled;
static uint64_t start;

static int tokens(char *line, size_t capacity, char **fields, size_t count)
{
    char *cursor;
    if (!fgets(line, capacity, stdin) || !strchr(line, '\n'))
        return -1;
    char *word = strtok_r(line, " \n", &cursor);
    for (size_t i = 0; i < count; ++i) {
        if (!word)
            return -1;
        fields[i] = word;
        word = strtok_r(NULL, " \n", &cursor);
    }
    return word ? -1 : 0;
}

static int number(const char *word, uint64_t max, uint64_t *value)
{
    if (!*word || strspn(word, "0123456789") != strlen(word))
        return -1;
    errno = 0;
    uintmax_t n = strtoumax(word, NULL, 10);
    if (errno || n > max)
        return -1;
    *value = (uint64_t)n;
    return 0;
}

static int hex(const char *word, struct bytes *bytes)
{
    static const char digits[] = "0123456789abcdef";
    size_t length = strcmp(word, "-") ? strlen(word) : 0;
    if (length % 2 || length > 2 * PAYLOAD)
        return -1;
    bytes->size = length / 2;
    for (size_t i = 0; i < length; i += 2) {
        const char *hi = strchr(digits, word[i]), *lo = strchr(digits, word[i + 1]);
        if (!hi || !lo)
            return -1;
        bytes->data[i / 2] = (unsigned char)(16 * (hi - digits) + (lo - digits));
    }
    return 0;
}

static int same(const struct bytes *a, const struct bytes *b)
{
    return a->size == b->size && memcmp(a->data, b->data, a->size) == 0;
}

static int read_request(void)
{
    char line[4 * PAYLOAD + 128], *field[6];
    uint64_t a, b, c, d;
    if (tokens(line, sizeof(line), field, 5) || strcmp(field[0], PROTOCOL) ||
        number(field[1], PEERS, &a) || number(field[2], PEERS, &b) ||
        number(field[3], OPERATIONS, &c) || number(field[4], RULES, &d) || !a || !b || !c || !d)
        return -1;
    sender_count = a; service_count = b; operation_count = c; rule_count = d;
    for (size_t i = 0; i < sender_count; ++i) {
        if (tokens(line, sizeof(line), field, 2) || number(field[0], INT_MAX, &a) || number(field[1], INT_MAX, &b))
            return -1;
        senders[i].policy = (int)a;
        senders[i].priority = (int)b;
        for (size_t j = 0; j < service_count; ++j)
            senders[i].coids[j] = -1;
    }
    for (size_t i = 0; i < service_count; ++i) {
        if (tokens(line, sizeof(line), field, 1) || number(field[0], INT_MAX, &a))
            return -1;
        services[i].index = i;
        services[i].state = (uint32_t)a;
        services[i].channel = -1;
    }
    for (size_t i = 0; i < rule_count; ++i) {
        struct rule *rule = &rules[i];
        if (tokens(line, sizeof(line), field, 6) || number(field[0], service_count - 1, &a) ||
            number(field[1], INT_MAX, &b) || number(field[2], INT_MAX, &c) || number(field[3], INT_MAX, &d) ||
            hex(field[4], &rule->request) || hex(field[5], &rule->response))
            return -1;
        rule->service = a; rule->state = (uint32_t)b; rule->next = (uint32_t)c; rule->status = (int)d;
        for (size_t j = 0; j < i; ++j)
            if (rules[j].service == a && rules[j].state == b && same(&rules[j].request, &rule->request))
                return -1;
    }
    uint64_t previous[PEERS] = {0};
    unsigned used_senders = 0;
    for (size_t i = 0; i < operation_count; ++i) {
        struct operation *op = &operations[i];
        if (tokens(line, sizeof(line), field, 4) || number(field[0], sender_count - 1, &a) ||
            number(field[1], service_count - 1, &b) || number(field[2], 5 * SECOND, &op->offset) ||
            op->offset < previous[a] || hex(field[3], &op->request))
            return -1;
        previous[a] = op->offset;
        op->sender = a; op->service = b;
        ++services[b].count;
        used_senders |= 1u << a;
    }
    for (size_t i = 0; i < service_count; ++i)
        if (!services[i].count)
            return -1;
    return used_senders == (1u << sender_count) - 1 && getchar() == EOF && feof(stdin) ? 0 : -1;
}

static int time_ns(uint64_t *value)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now))
        return -1;
    *value = (uint64_t)now.tv_sec * SECOND + (uint64_t)now.tv_nsec;
    return 0;
}

static const struct rule *transition(const struct service *service, const struct bytes *request)
{
    for (size_t i = 0; i < rule_count; ++i)
        if (rules[i].service == service->index && rules[i].state == service->state && same(&rules[i].request, request))
            return &rules[i];
    return NULL;
}

static void *serve(void *arg)
{
    struct service *service = arg;
    for (size_t i = 0; i < service->count; ++i) {
        struct bytes request;
        struct _msg_info info;
        uint64_t limit = 8 * SECOND;
        if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_RECEIVE, NULL, &limit, NULL) == -1)
            break;
        rcvid_t rcvid = MsgReceive(service->channel, &request, sizeof(request), &info);
        if (rcvid <= 0 || info.pid != getpid() || (size_t)info.msglen != sizeof(request) || request.size > PAYLOAD)
            break;
        const struct rule *rule = transition(service, &request);
        if (!rule) {
            MsgError(rcvid, EINVAL);
            break;
        }
        service->state = rule->next;
        struct reply reply = { .state = service->state, .request = request, .response = rule->response, .valid = 1 };
        if (MsgReply(rcvid, rule->status, &reply, sizeof(reply)) == -1)
            break;
        if (i + 1 == service->count)
            return NULL;
    }
    service->failed = 1;
    return NULL;
}

static int send_operation(struct sender *sender, struct operation *op)
{
    uint64_t target = start + op->offset, before, after, limit = 100 * 1000 * 1000;
    struct timespec deadline = { (time_t)(target / SECOND), (long)(target % SECOND) };
    int error;
    do {
        error = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &deadline, NULL);
    } while (error == EINTR);
    if (error || time_ns(&before) || before < start ||
        TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY, NULL, &limit, NULL) == -1)
        return -1;
    op->status = MsgSend(sender->coids[op->service], &op->request, sizeof(op->request), &op->reply, sizeof(op->reply));
    if (op->status < 0 || time_ns(&after) || after < before || !op->reply.valid ||
        op->reply.request.size > PAYLOAD || op->reply.response.size > PAYLOAD)
        return -1;
    op->actual = before - start;
    op->duration = after - before;
    return 0;
}

static void *send_messages(void *arg)
{
    struct sender *sender = arg;
    int policy;
    struct sched_param configured;
    int bad_schedule = pthread_getschedparam(pthread_self(), &policy, &configured) ||
        policy != sender->policy || configured.sched_priority != sender->priority;
    pthread_mutex_lock(&gate);
    cancelled |= bad_schedule;
    ++ready_count;
    pthread_cond_broadcast(&ready);
    while (!released)
        pthread_cond_wait(&ready, &gate);
    int skip = cancelled;
    pthread_mutex_unlock(&gate);
    if (!skip)
        for (size_t i = 0; i < operation_count; ++i)
            if (operations[i].sender == (size_t)(sender - senders) && send_operation(sender, &operations[i])) {
                sender->failed = 1;
                break;
            }
    return NULL;
}

static int start_sender(struct sender *sender)
{
    pthread_attr_t attr;
    struct sched_param schedule = { .sched_priority = sender->priority };
    if (pthread_attr_init(&attr))
        return -1;
    int result = pthread_attr_setinheritsched(&attr, PTHREAD_EXPLICIT_SCHED) ||
        pthread_attr_setschedpolicy(&attr, sender->policy) || pthread_attr_setschedparam(&attr, &schedule) ||
        pthread_create(&sender->thread, &attr, send_messages, sender);
    pthread_attr_destroy(&attr);
    return result;
}

static int execute(void)
{
    size_t service_threads = 0, sender_threads = 0;
    int failed = 0;
    for (size_t i = 0; i < service_count; ++i) {
        services[i].channel = ChannelCreate(_NTO_CHF_PRIVATE);
        if (services[i].channel == -1)
            goto cleanup;
    }
    for (size_t i = 0; i < operation_count; ++i) {
        struct operation *op = &operations[i];
        int *coid = &senders[op->sender].coids[op->service];
        if (*coid == -1) {
            *coid = ConnectAttach(0, getpid(), services[op->service].channel, _NTO_SIDE_CHANNEL, 0);
            if (*coid == -1)
                goto cleanup;
        }
    }
    while (service_threads < service_count && !pthread_create(&services[service_threads].thread, NULL, serve, &services[service_threads]))
        ++service_threads;
    if (service_threads != service_count)
        goto cleanup;
    while (sender_threads < sender_count && !start_sender(&senders[sender_threads]))
        ++sender_threads;

cleanup:
    pthread_mutex_lock(&gate);
    while (ready_count < sender_threads)
        pthread_cond_wait(&ready, &gate);
    if (sender_threads != sender_count || time_ns(&start))
        cancelled = 1;
    start += 10 * 1000 * 1000;
    released = 1;
    pthread_cond_broadcast(&ready);
    pthread_mutex_unlock(&gate);
    failed = cancelled;
    for (size_t i = 0; i < sender_threads; ++i)
        failed |= pthread_join(senders[i].thread, NULL) || senders[i].failed;
    for (size_t i = 0; i < sender_count; ++i)
        for (size_t j = 0; j < service_count; ++j)
            if (senders[i].coids[j] != -1)
                failed |= ConnectDetach(senders[i].coids[j]) == -1;
    for (size_t i = 0; i < service_count; ++i)
        if (services[i].channel != -1)
            failed |= ChannelDestroy(services[i].channel) == -1;
    for (size_t i = 0; i < service_threads; ++i)
        failed |= pthread_join(services[i].thread, NULL) || services[i].failed;
    return failed ? -1 : 0;
}

static int print_bytes(const struct bytes *bytes)
{
    if (!bytes->size)
        return putchar('-') == EOF ? -1 : 0;
    for (size_t i = 0; i < bytes->size; ++i)
        if (printf("%02x", (unsigned)bytes->data[i]) < 0)
            return -1;
    return 0;
}

int dlab_run_stand_ins(void)
{
    if (read_request() || execute()) {
        fputs("dlab-isolated-replay: invalid stand-in request, unavailable scheduling, or failed transition/IPC\n", stderr);
        return 2;
    }
    if (puts(PROTOCOL) == EOF)
        return 2;
    for (size_t i = 0; i < operation_count; ++i) {
        const struct operation *op = &operations[i];
        if (printf("%zu %" PRIu64 " %" PRIu64 " %ld %" PRIu32 " ", i, op->actual, op->duration,
                   op->status, op->reply.state) < 0 || print_bytes(&op->reply.request) ||
            putchar(' ') == EOF || print_bytes(&op->reply.response) || putchar('\n') == EOF)
            return 2;
    }
    return fflush(stdout) ? 2 : 0;
}
