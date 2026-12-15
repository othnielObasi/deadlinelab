#include "dlab_ipc.h"
#include <time.h>

int main(void)
{
    if (dlab_rec_init("live-native") != 1) return 1;
    const struct timespec pause = {0, 20000000L};
    for (int i = 0; i < 1000; i++) {
        dlab_rec_mark(77, i);
        nanosleep(&pause, 0);
    }
    dlab_rec_close();
    return 0;
}
