/* Pendant board. Not compiled here.
 *
 * First boot is from the SWD 3V3 pad, not from the NFC field.
 * Factory I2C password is eight 0x00 bytes. Present it to system
 * address 0x57 at register 0x0900 (17 bytes: password, 0x09, password).
 * Then write EH_MODE = 0 in system config 0x0002, and MB_MODE = 1
 * in the FTM register 0x000D. After that the field enables V_EH.
 *
 * User memory 7-bit address is 0x53. Mailbox is 0x2008 .. 0x2107.
 */
#pragma once

#include <stdint.h>

#define BOARD_VDD_MV 3000

/* STM32L031G6U6 */
#define PIN_RST    0   /* PA0 */
#define PIN_DC     1   /* PA1 */
#define PIN_BUSY   2   /* PA2, input */
#define PIN_VSENSE 3   /* PA3, ADC */
#define PIN_CS     4   /* PA4 */
#define PIN_SCK    5   /* PA5, SPI1 */
#define PIN_MOSI   7   /* PA7, SPI1 */
#define PIN_GPO    8   /* PA8, ST25DV open-drain, active low */
#define PIN_SCL    9   /* PA9, I2C1 AF1 */
#define PIN_SDA    10  /* PA10, I2C1 AF1 */

/* JD79661 (4-color) is busy while BUSY is low.
 * Spectra 6 (6-color) is busy while BUSY is high. */
#define PANEL_4COLOR 4
#define PANEL_6COLOR 6

#define IMG_MAGIC_0 0xE1
#define IMG_MAGIC_1 0x54

/* 4-color 152x152 at 2 bits is 5776 bytes and fits in 8 KB.
 * 6-color 240x240 at 4 bits is 28800 bytes: stream it into the
 * panel RAM before the booster is enabled. */
#define PANEL4_W 152
#define PANEL4_H 152
#define PANEL6_W 240
#define PANEL6_H 240

/* Start a refresh only when the divider on PA3 says VRECT is
 * high enough. R5 = R6 = 2.2 M, so the pin is half of VRECT.
 * 3.3 V at VRECT is about 1.65 V at the pin. */
#define VRECT_REFRESH_MIN_MV 3300
