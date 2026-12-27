#include <stdint.h>

typedef struct {
    uint8_t tag;
    uint32_t sequence;
    int16_t samples[3];
} Packet;

volatile uint32_t factor = 3;
volatile Packet reading;
volatile uint16_t history[8] __attribute__((section(".ccmram")));

uint32_t scale(uint32_t value) {
    return value * factor;
}

void sample(void) {
    history[0] = scale(reading.sequence);
}
