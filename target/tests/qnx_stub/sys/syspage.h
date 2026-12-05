/* TEST-ONLY stand-in for <sys/syspage.h>. Never used for QNX builds. */
#ifndef DLAB_TEST_STUB_SYSPAGE_H
#define DLAB_TEST_STUB_SYSPAGE_H
#include <stdint.h>
struct dlab_stub_qtime { uint64_t cycles_per_sec; };
extern struct dlab_stub_qtime dlab_stub_qtime_entry;
#define SYSPAGE_ENTRY(e) (&dlab_stub_##e##_entry)
#endif
