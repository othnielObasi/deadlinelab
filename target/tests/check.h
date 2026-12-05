/* check.h - tiny test helpers for the target unit tests. SPDX-License-Identifier: Apache-2.0 */
#ifndef DLAB_CHECK_H
#define DLAB_CHECK_H
#include <stdio.h>
#include <stdlib.h>

static int g_checks, g_failures;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_failures++; \
    fprintf(stderr, "  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)
#define RUN(fn) do { int before = g_failures; fn(); \
    printf("%s %s\n", g_failures == before ? "ok  " : "FAIL", #fn); } while (0)

static int report(void)
{
    printf("%d checks, %d failed\n", g_checks, g_failures);
    return g_failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
#endif
