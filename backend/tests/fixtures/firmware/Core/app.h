#ifndef APP_H
#define APP_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
typedef struct { volatile uint8_t ready; uint16_t level; } Status_t;
extern Status_t g_status;
extern uint32_t g_ticks;
extern volatile uint32_t g_events;
extern uint32_t g_guarded;
extern uint32_t g_config;
#define WAIT_MS(x) HAL_Delay(x)
void Control_Step(void);
void Log_Value(int value);
#ifdef __cplusplus
}
#endif
#endif
