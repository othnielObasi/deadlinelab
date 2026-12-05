# DeadlineLab top-level build.
#   make target   build QNX target binaries (needs qnxsdp-env.sh sourced)
#   make host     install the dlab CLI in editable mode
#   make web      copy dashboard/index.html into the host package (done by host and test)
#   make test     run the C unit tests (on Linux) and the host test suite
#   make check    run every production gate a machine can check (see AGENTS.md)

QCC_VARIANT ?= gcc_ntox86_64
ARCH        ?= x86_64

all: target host

target:
	$(MAKE) -C target QCC_VARIANT=$(QCC_VARIANT) ARCH=$(ARCH)

web:
	cp dashboard/index.html host/dlab/web/index.html

host: web
	python3 -m pip install -e "host[dev]"

test: web
	$(MAKE) -C target host-test
	cd host && python3 -m pytest -q tests

check: web
	bash scripts/check-release.sh

check-release: web
	bash scripts/check-release.sh --release

clean:
	$(MAKE) -C target clean

.PHONY: all target host web test check check-release clean
