"""Exercise concurrent senders against the native service-worker model."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope='module')
def service_executor(tmp_path_factory):
    compiler = shutil.which('cc')
    if sys.platform != 'linux' or not compiler:
        pytest.skip('Linux C compiler required')
    target = Path(__file__).resolve().parents[2] / 'target'
    build = tmp_path_factory.mktemp('adas-service-native')
    (build / 'sys').mkdir()
    (build / 'sys/neutrino.h').write_text('''
#include_next <sys/neutrino.h>
#define _NTO_CHF_PRIVATE 0x10
#define _NTO_TIMEOUT_RECEIVE 1
#define _NTO_TIMEOUT_SEND 2
#define _NTO_TIMEOUT_REPLY 4
int ChannelDestroy(int);
int TimerTimeout(clockid_t, int, const void *, const uint64_t *, uint64_t *);
''')
    (build / 'transport.c').write_text('''
#include <assert.h>
#include <pthread.h>
#include <string.h>
#include <sys/neutrino.h>
#include <unistd.h>
struct slot { const void *input; void *output; size_t size, capacity; int pending, answered; };
static struct slot slots[8];
static int next, closed;
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
int ChannelCreate(unsigned flags) { assert(flags == _NTO_CHF_PRIVATE); return 1; }
int ChannelDestroy(int channel) {
    assert(channel == 1); pthread_mutex_lock(&mutex); closed = 1;
    pthread_cond_broadcast(&changed); pthread_mutex_unlock(&mutex); return 0;
}
int ConnectAttach(uint32_t node, pid_t pid, int channel, unsigned side, int flags) {
    assert(!node && pid == getpid() && channel == 1 && side == _NTO_SIDE_CHANNEL && !flags);
    return ++next;
}
int ConnectDetach(int connection) { assert(connection > 0); return 0; }
int TimerTimeout(clockid_t clock, int flags, const void *notice, const uint64_t *timeout, uint64_t *old) {
    assert(clock == CLOCK_MONOTONIC && !notice && timeout && !old); (void)flags; return 0;
}
long MsgSend(int connection, const void *data, size_t size, void *out, size_t capacity) {
    pthread_mutex_lock(&mutex); struct slot *s = &slots[connection];
    s->input = data; s->size = size; s->output = out; s->capacity = capacity; s->pending = 1;
    pthread_cond_broadcast(&changed);
    while (!s->answered && !closed) pthread_cond_wait(&changed, &mutex);
    int rc = closed ? -1 : 0; pthread_mutex_unlock(&mutex); return rc;
}
rcvid_t MsgReceive(int channel, void *out, size_t capacity, struct _msg_info *info) {
    assert(channel == 1); pthread_mutex_lock(&mutex);
    for (;;) {
        if (closed) { pthread_mutex_unlock(&mutex); return -1; }
        for (int i = 1; i <= next; ++i) if (slots[i].pending) {
            struct slot *s = &slots[i]; assert(s->size <= capacity);
            memcpy(out, s->input, s->size); info->pid = getpid(); info->msglen = s->size;
            s->pending = 0; pthread_mutex_unlock(&mutex); return i;
        }
        pthread_cond_wait(&changed, &mutex);
    }
}
int MsgReply(rcvid_t id, long status, const void *data, size_t size) {
    assert(status == 0); pthread_mutex_lock(&mutex); struct slot *s = &slots[id];
    assert(size <= s->capacity); memcpy(s->output, data, size); s->answered = 1;
    pthread_cond_broadcast(&changed); pthread_mutex_unlock(&mutex); return 0;
}
int MsgError(rcvid_t id, int error) { (void)id; (void)error; return -1; }
''')
    binary = build / 'executor'
    subprocess.run([compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-pthread',
                    '-I', str(build), '-I', str(target / 'tests/qnx_stub'), '-I', str(target / 'include'),
                    str(target / 'dlab-replay/dlab-isolated-replay.c'),
                    str(target / 'dlab-replay/dlab-stand-ins.c'), str(build / 'transport.c'),
                    '-o', str(binary)], check=True, capture_output=True, text=True)
    return binary


def test_two_workers_reduce_a_query_waiting_behind_a_tile(service_executor):
    def run(workers):
        request = ('DLAB-STAND-IN-1 2 1 2 2\n0 0\n0 0\n'
                   f'0 {workers} 1\n'
                   '0 0 0 0 aa - 15000000\n0 0 0 0 bb 1122 200000\n'
                   '0 0 0 aa\n1 0 2000000 bb\n')
        result = subprocess.run([service_executor, '--private-stand-ins'], input=request,
                                text=True, capture_output=True, timeout=10)
        assert result.returncode == 0, result.stderr
        rows = result.stdout.splitlines()
        assert len(rows) == 3
        query = rows[2].split()
        assert query[-2:] == ['bb', '1122']
        return int(query[2]), int(query[4])
    single, single_active = run(1)
    dual, dual_active = run(2)
    assert single > 5_000_000 and single_active == 1
    assert dual < single - 2_000_000 and dual_active == 2
