#include "app.h"
#include "hal.h"

extern TIM_HandleTypeDef htim1;

void TIM1_IRQHandler(void)
{
  HAL_TIM_IRQHandler(&htim1);
}

void ADC_IRQHandler(void)
{
  Control_Step();
  return;
  Log_Value(3);
}
