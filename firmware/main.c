/* Skeleton only. It shows the order of operations.
 * It has not been compiled or run on the board.
 *
 * Clock is MSI at about 2 MHz. There is no crystal and no radio.
 * Unused pins stay analog.
 */
#include "board.h"

/* Image record inside the ST25DV mailbox, then repeated until done.
 *   0  0xE1 0x54
 *   2  panel: 4 or 6
 *   3  flags, bit0 = last chunk
 *   4  offset, little endian
 *   6  length of payload, 1..200
 *   8  payload
 * The MCU writes back one byte: bit0 = ack, bits 1..7 = VRECT in 0.1 V.
 */
struct img_chunk {
    uint8_t magic0;
    uint8_t magic1;
    uint8_t panel;
    uint8_t flags;
    uint16_t offset;
    uint8_t length;
    uint8_t data[200];
};

static int vrect_ok(void) {
    /* Read VREFINT and PA3, compute VRECT, compare with VRECT_REFRESH_MIN_MV. */
    return 0;
}

static void panel_begin(int panel) {
    /* Booster stays off while bytes are written into panel RAM.
     * 4-color BUSY is active low. 6-color BUSY is active high.
     * Do not fit R16 and C17 at the same time. */
    (void)panel;
}

static void panel_refresh(int panel) {
    (void)panel;
    /* Enable the booster only after the RAM write. Hold until BUSY releases.
     * 4-color is about 26 s, 6-color about 27 s. */
}

int main(void) {
    /* One-time, from the SWD pad: present the I2C password, set EH_MODE
     * and MB_MODE. See board.h. */
    for (;;) {
        /* Wait for GPO, read a mailbox chunk, store it, ack with voltage.
         * When the last chunk is in, refresh only if vrect_ok(). */
        if (vrect_ok()) {
            panel_begin(PANEL_4COLOR);
            panel_refresh(PANEL_4COLOR);
        }
    }
}
