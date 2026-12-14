"""Integration tests for the native executor's provenance and timer protocol."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


@pytest.fixture(scope='module')
def native_executor(tmp_path_factory):
    compiler = shutil.which('cc')
    if sys.platform != 'linux' or not compiler:
        pytest.skip('Linux C compiler required for QNX IPC stub test')
    target = Path(__file__).resolve().parents[2] / 'target'
    build = tmp_path_factory.mktemp('stand-in-evidence-native')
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
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static unsigned char payload[2048];
static void *response;
static size_t length, response_capacity;
static int awaiting, answered, closed;
int ChannelCreate(unsigned flags) { assert(flags == _NTO_CHF_PRIVATE); return 1; }
int ChannelDestroy(int channel) {
    assert(channel == 1); pthread_mutex_lock(&mutex); closed = 1;
    pthread_cond_broadcast(&changed); pthread_mutex_unlock(&mutex); return 0;
}
int ConnectAttach(uint32_t node, pid_t pid, int channel, unsigned side, int flags) {
    assert(!node && pid == getpid() && channel == 1 && side == _NTO_SIDE_CHANNEL && !flags); return 2;
}
int ConnectDetach(int connection) { assert(connection == 2); return 0; }
int TimerTimeout(clockid_t clock, int flags, const void *notice, const uint64_t *timeout, uint64_t *old) {
    assert(clock == CLOCK_MONOTONIC && !notice && timeout && !old);
    assert(flags == _NTO_TIMEOUT_RECEIVE || flags == (_NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY)); return 0;
}
long MsgSend(int connection, const void *data, size_t size, void *out, size_t capacity) {
    assert(connection == 2 && size <= sizeof(payload)); pthread_mutex_lock(&mutex);
    length = size; response = out; response_capacity = capacity; awaiting = 1; answered = 0;
    memcpy(payload, data, size); pthread_cond_broadcast(&changed);
    while (!answered && !closed) pthread_cond_wait(&changed, &mutex);
    long status = closed ? -1 : 0; pthread_mutex_unlock(&mutex); return status;
}
rcvid_t MsgReceive(int channel, void *out, size_t capacity, struct _msg_info *info) {
    assert(channel == 1); pthread_mutex_lock(&mutex);
    while (!awaiting && !closed) pthread_cond_wait(&changed, &mutex);
    if (closed) { pthread_mutex_unlock(&mutex); return -1; }
    assert(length <= capacity); memcpy(out, payload, length); info->pid = getpid();
    info->msglen = length; awaiting = 0; pthread_mutex_unlock(&mutex); return 3;
}
int MsgReply(rcvid_t receive, long status, const void *data, size_t size) {
    assert(receive == 3 && status == 0 && size <= response_capacity); pthread_mutex_lock(&mutex);
    memcpy(response, data, size); answered = 1; pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&mutex); return 0;
}
int MsgError(rcvid_t receive, int error) { (void)receive; (void)error; return -1; }
''')
    binary = build / 'executor'
    subprocess.run([compiler, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-pthread',
                    '-I', str(build), '-I', str(target / 'tests/qnx_stub'), '-I', str(target / 'include'),
                    str(target / 'dlab-replay/dlab-isolated-replay.c'), str(target / 'dlab-replay/dlab-stand-ins.c'),
                    str(build / 'transport.c'), '-o', str(binary)], check=True, capture_output=True, text=True)
    return binary


def test_evidence_reports_linux_source_and_measured_wakeup(native_executor):
    digest = 'a' * 64
    request = (f'DLAB-STAND-IN-2 1 1 1 1 run01 scenario1 base {digest} {digest}\n'
               '0 0\n0\n0 0 1 0 aa 11\n0 0 0 aa\n')
    result = subprocess.run([native_executor, '--private-stand-ins-evidence'], input=request,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    header, observation = result.stdout.splitlines()
    assert header == (f'DLAB-STAND-IN-2 linux-test-build clock_nanosleep CLOCK_MONOTONIC '
                      f'1000000000 run01 scenario1 base {digest} {digest}')
    index, actual, duration, wake, status, state, request_hex, response_hex = observation.split()
    assert index == '0' and int(actual) >= int(wake) >= 0 and int(duration) >= 0
    assert (status, state, request_hex, response_hex) == ('0', '1', 'aa', '11')


def test_malformed_identity_fails_without_emitting_evidence(native_executor):
    digest = 'a' * 64
    request = (f'DLAB-STAND-IN-2 1 1 1 1 invalid.name scenario1 base {digest} {digest}\n'
               '0 0\n0\n0 0 1 0 aa 11\n0 0 0 aa\n')
    result = subprocess.run([native_executor, '--private-stand-ins-evidence'], input=request,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 2 and not result.stdout
