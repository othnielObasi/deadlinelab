/*
 * test_plan.c - replay plan parsing, validation and schedule maths.
 * SPDX-License-Identifier: Apache-2.0
 */
#include "dlab_plan.h"
#include "check.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static const char *GOOD =
    "# made by dlab replay-plan\n"
    "dlab-replay-plan 1\n"
    "source estop-fixed\n"
    "trial 5281\n"
    "deadline_us 5000\n"
    "repeat 3\n"
    "spacing_us 20000\n"
    "lead_us 2000\n"
    "burst -340 5660 30\n";

static void test_parses_a_good_plan(void)
{
    dlab_plan_t p;
    char err[200] = "";
    CHECK(dlab_plan_parse(GOOD, &p, err, sizeof err) == 0);
    CHECK(strcmp(p.source, "estop-fixed") == 0);
    CHECK(p.trial == 5281 && p.deadline_us == 5000 && p.repeat == 3 && p.spacing_us == 20000);
    CHECK(p.nbursts == 1 && p.bursts[0].start_us == -340 && p.bursts[0].end_us == 5660 && p.bursts[0].priority == 30);
}

static void test_schedule_offsets(void)
{
    dlab_plan_t p;
    char err[200];
    CHECK(dlab_plan_parse(GOOD, &p, err, sizeof err) == 0);
    CHECK(dlab_plan_first_signal_us(&p) == 2000);             /* lead wins over the 340 us pre-roll */
    CHECK(dlab_plan_signal_at_us(&p, 2) == 2000 + 2 * 20000);
    CHECK(dlab_plan_burst_start_us(&p, 1, 0) == 2000 + 20000 - 340);
    CHECK(dlab_plan_burst_end_us(&p, 1, 0) == 2000 + 20000 + 5660);
}

static void test_early_burst_pushes_first_signal_later(void)
{
    dlab_plan_t p;
    char err[200];
    const char *text = "dlab-replay-plan 1\ntrial 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\nlead_us 100\nburst -9000 2000 30\n";
    CHECK(dlab_plan_parse(text, &p, err, sizeof err) == 0);
    CHECK(dlab_plan_first_signal_us(&p) == 9000);
    CHECK(dlab_plan_burst_start_us(&p, 0, 0) == 0);           /* never scheduled before time zero */
}

static void test_overlapping_bursts_are_merged(void)
{
    dlab_plan_t p;
    char err[200];
    const char *text = "dlab-replay-plan 1\ntrial 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\n"
                       "burst 3000 4000 20\nburst -100 1000 30\nburst 500 2000 40\n";
    CHECK(dlab_plan_parse(text, &p, err, sizeof err) == 0);
    CHECK(p.nbursts == 2);
    CHECK(p.bursts[0].start_us == -100 && p.bursts[0].end_us == 2000 && p.bursts[0].priority == 40);
    CHECK(p.bursts[1].start_us == 3000);
}

static void expect_error(const char *text, const char *fragment)
{
    dlab_plan_t p;
    char err[200] = "";
    CHECK(dlab_plan_parse(text, &p, err, sizeof err) == -1);
    if (strstr(err, fragment) == NULL) {
        fprintf(stderr, "  expected error containing '%s', got '%s'\n", fragment, err);
        CHECK(0);
    }
}

static void test_rejects_bad_plans(void)
{
    expect_error("trial 1\n", "dlab-replay-plan 1");
    expect_error("dlab-replay-plan 2\ntrial 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\n", "version 1");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 0\nspacing_us 50000\n", "repeat");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\nburst 10 5 30\n", "end after");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\nburst 0 5 300\n", "priority");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\nwhatever 3\n", "unknown keyword");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 2\nspacing_us 8000\nburst -340 5660 30\n", "overlap");
    expect_error("dlab-replay-plan 1\ndeadline_us five\n", "whole number");
}

/* Regression: out-of-range numbers must be rejected, never wrapped or overflowed. */
static void test_rejects_numbers_that_would_wrap_or_overflow(void)
{
    const char *head = "dlab-replay-plan 1\ndeadline_us 5000\nspacing_us 50000\n";
    char buf[512];
    snprintf(buf, sizeof buf, "%srepeat 4294967301\n", head);          /* would narrow to 5 */
    expect_error(buf, "repeat");
    snprintf(buf, sizeof buf, "%srepeat 1\nburst -9000000000000 5 30\n", head);
    expect_error(buf, "within 10 s");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 2\nspacing_us 9000000000000000000\n", "spacing_us");
    expect_error("dlab-replay-plan 1\ndeadline_us 5000\nrepeat 1\nspacing_us 50000\ntrial -3\n", "trial");
}

static void test_recorded_response_is_read(void)
{
    dlab_plan_t p;
    char err[200] = "";
    char buf[512];
    snprintf(buf, sizeof buf, "%srecorded_response_us 5940.2\n", GOOD);
    CHECK(dlab_plan_parse(buf, &p, err, sizeof err) == 0);
    CHECK(p.recorded_response_us > 5940.1 && p.recorded_response_us < 5940.3);
    expect_error("dlab-replay-plan 1\nrecorded_response_us lots\n", "recorded_response_us");
}

/* Regression: a plan file of exactly 16383 bytes fits and must load. */
static void test_plan_file_at_the_size_limit_loads(void)
{
    char path[] = "/tmp/dlab-plan-test-XXXXXX";
    int fd = mkstemp(path);
    CHECK(fd != -1);
    FILE *f = fdopen(fd, "w");
    size_t n = fwrite(GOOD, 1, strlen(GOOD), f);
    while (n < 16383 - 1) { fputc('#', f); n++; }    /* one long-ish comment run, broken into lines */
    fputc('\n', f);
    fclose(f);
    dlab_plan_t p;
    char err[200] = "";
    int rc = dlab_plan_load(path, &p, err, sizeof err);
    CHECK(rc != 0 && strstr(err, "too long") != NULL);   /* the comment is one 16 KB line: rejected for length */
    f = fopen(path, "w");
    n = fwrite(GOOD, 1, strlen(GOOD), f);
    while (n + 11 <= 16383) { fputs("# padding\n", f); n += 10; }
    while (n < 16383) { fputc('\n', f); n++; }
    fclose(f);
    err[0] = '\0';
    CHECK(dlab_plan_load(path, &p, err, sizeof err) == 0);
    f = fopen(path, "a");
    fputc('\n', f);                                       /* one byte more is too big */
    fclose(f);
    CHECK(dlab_plan_load(path, &p, err, sizeof err) != 0 && strstr(err, "too large") != NULL);
    remove(path);
}

int main(void)
{
    RUN(test_parses_a_good_plan);
    RUN(test_schedule_offsets);
    RUN(test_early_burst_pushes_first_signal_later);
    RUN(test_overlapping_bursts_are_merged);
    RUN(test_rejects_bad_plans);
    RUN(test_rejects_numbers_that_would_wrap_or_overflow);
    RUN(test_recorded_response_is_read);
    RUN(test_plan_file_at_the_size_limit_loads);
    return report();
}
