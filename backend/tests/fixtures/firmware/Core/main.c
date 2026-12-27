#include "app.h"
#include "hal.h"

Status_t g_status;
uint32_t g_ticks;
volatile uint32_t g_events;
uint32_t g_guarded;
uint32_t g_config;

static void Report(void)
{
  if (g_ticks > 100) { Log_Value(1); }
}

int main(void)
{
  HAL_Init();
  g_config = 5;
  while (1)
  {
    Report();
    if (g_status.ready) { g_events |= 1u; }
    __disable_irq();
    g_guarded = 0;
    __enable_irq();
  }
}

void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  g_ticks++;
  g_guarded++;
  g_events++;
  g_status.ready = 1;
  if (g_config) { Control_Step(); }
}
