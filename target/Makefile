# DeadlineLab target build.
#
# QNX (source qnxsdp-env.sh first):
#   make                                              x86_64 QEMU target (default)
#   make QCC_VARIANT=gcc_ntoaarch64le ARCH=aarch64le  Raspberry Pi / ARM QEMU
#   -> bin/<arch>/
#
# Linux unit tests of the portable parts (ring, recording wrappers, plan
# parser, recorder), using test-only stand-ins for the QNX headers:
#   make host-test
#   -> build/host/

QCC_VARIANT ?= gcc_ntox86_64
ARCH        ?= x86_64
CC          := qcc -V$(QCC_VARIANT)
CFLAGS      ?= -O2 -Wall -Wextra -std=gnu11
CFLAGS      += -Iinclude
BIN         := bin/$(ARCH)

LIB_SRC  := libdlab_ipc/dlab_ring.c libdlab_ipc/dlab_ipc.c libdlab_ipc/dlab_plan.c
HEADERS  := $(wildcard include/*.h)

PROGRAMS := estop-sensor estop-controller estop-actuator log-server dlab-fault dlab-recorder dlab-replay

PRELOAD_SRC := libdlab_preload/dlab_preload.c libdlab_ipc/dlab_ipc.c libdlab_ipc/dlab_ring.c

all: $(addprefix $(BIN)/,$(PROGRAMS)) $(BIN)/libdlab_preload.so

# Record existing programs without rebuilding them: LD_PRELOAD=libdlab_preload.so
$(BIN)/libdlab_preload.so: $(PRELOAD_SRC) libdlab_preload/dlab_preload.h $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -shared -fPIC -DDLAB_PRELOAD -Ilibdlab_preload -o $@ $(PRELOAD_SRC)

$(BIN):
	mkdir -p $@

# Every program links the recording library; recording stays off unless DLAB_RECORD=1.
# One rule per program: a pattern rule like workload/%/%.c cannot work, because
# make substitutes only the first % in a prerequisite.
$(BIN)/estop-sensor: workload/estop-sensor/estop-sensor.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/estop-controller: workload/estop-controller/estop-controller.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/estop-actuator: workload/estop-actuator/estop-actuator.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/log-server: workload/log-server/log-server.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/dlab-fault: dlab-fault/dlab-fault.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/dlab-recorder: dlab-recorder/dlab-recorder.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

$(BIN)/dlab-replay: dlab-replay/dlab-replay.c $(LIB_SRC) $(HEADERS) | $(BIN)
	$(CC) $(CFLAGS) -o $@ $< $(LIB_SRC)

# Opt-in QNX private echo executor for general replay experiments.
isolated-replay: $(BIN)/dlab-isolated-replay

$(BIN)/dlab-isolated-replay: dlab-replay/dlab-isolated-replay.c dlab-replay/dlab-stand-ins.c | $(BIN)
	$(CC) $(CFLAGS) -o $@ $^

.PHONY: isolated-replay

# ---------------------------------------------------------------- Linux tests
HOST_CC     ?= cc
HOST_CFLAGS := -std=gnu11 -O2 -g -Wall -Wextra -Werror -Iinclude -Itests/qnx_stub -Itests -pthread
HOST_LIBS   := -pthread -lrt
HOST_BIN    := build/host
FAKE        := tests/qnx_stub/fake_neutrino.c
HOST_TOOLS  := test_ring test_ipc test_plan ring_producer dlab-recorder dlab-replay \
               libfake_neutrino.so libdlab_preload.so preload_victim

host-build: $(addprefix $(HOST_BIN)/,$(HOST_TOOLS))

# Preload test: the fake kernel calls live in a shared library, as libc's do
# on QNX, so the preload library can sit in front of them.
$(HOST_BIN)/libfake_neutrino.so: $(FAKE) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -shared -fPIC -o $@ $(FAKE)

$(HOST_BIN)/libdlab_preload.so: $(PRELOAD_SRC) libdlab_preload/dlab_preload.h $(HEADERS) $(HOST_BIN)/libfake_neutrino.so
	$(HOST_CC) $(HOST_CFLAGS) -shared -fPIC -DDLAB_PRELOAD -Ilibdlab_preload -o $@ $(PRELOAD_SRC) \
		-L$(HOST_BIN) -lfake_neutrino -ldl $(HOST_LIBS)

$(HOST_BIN)/preload_victim: tests/preload_victim.c $(HOST_BIN)/libfake_neutrino.so
	$(HOST_CC) $(HOST_CFLAGS) -o $@ $< -L$(HOST_BIN) -lfake_neutrino -Wl,-rpath,'$$ORIGIN' $(HOST_LIBS)

$(HOST_BIN):
	mkdir -p $@

$(HOST_BIN)/test_ring: tests/test_ring.c libdlab_ipc/dlab_ring.c $(HEADERS) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -o $@ tests/test_ring.c libdlab_ipc/dlab_ring.c $(HOST_LIBS)

$(HOST_BIN)/test_plan: tests/test_plan.c libdlab_ipc/dlab_plan.c $(HEADERS) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -o $@ tests/test_plan.c libdlab_ipc/dlab_plan.c $(HOST_LIBS)

$(HOST_BIN)/%: tests/%.c $(LIB_SRC) $(FAKE) $(HEADERS) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -o $@ $< $(LIB_SRC) $(FAKE) $(HOST_LIBS)

$(HOST_BIN)/dlab-recorder: dlab-recorder/dlab-recorder.c $(LIB_SRC) $(FAKE) $(HEADERS) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -o $@ $< $(LIB_SRC) $(FAKE) $(HOST_LIBS)

$(HOST_BIN)/dlab-replay: dlab-replay/dlab-replay.c $(LIB_SRC) $(FAKE) $(HEADERS) | $(HOST_BIN)
	$(HOST_CC) $(HOST_CFLAGS) -o $@ $< $(LIB_SRC) $(FAKE) $(HOST_LIBS)

host-test: host-build
	$(HOST_BIN)/test_ring
	$(HOST_BIN)/test_ipc
	$(HOST_BIN)/test_plan

clean:
	rm -rf bin build

.PHONY: all host-build host-test clean
