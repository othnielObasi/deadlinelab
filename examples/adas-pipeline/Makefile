# The ADAS example pipeline: plain QNX programs, no DeadlineLab code.
#   source qnxsdp-env.sh && make -C examples/adas-pipeline   -> bin/x86_64/
QCC_VARIANT ?= gcc_ntox86_64
ARCH        ?= x86_64
CC          := qcc -V$(QCC_VARIANT)
CFLAGS      ?= -O2 -Wall -Wextra -std=gnu11
BIN         := bin/$(ARCH)
PROGRAMS    := camera perception planner map-server hmi brake-ecu

all: $(addprefix $(BIN)/,$(PROGRAMS))

$(BIN):
	mkdir -p $@

$(BIN)/%: %.c adas.h | $(BIN)
	$(CC) $(CFLAGS) -o $@ $<

clean:
	rm -rf bin

.PHONY: all clean
