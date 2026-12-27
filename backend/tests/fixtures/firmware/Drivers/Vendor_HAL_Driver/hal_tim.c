#include "hal.h"
__weak void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim) { (void)htim; }
void HAL_TIM_IRQHandler(TIM_HandleTypeDef *htim) { HAL_TIM_PeriodElapsedCallback(htim); }
void HAL_Init(void) { }
void HAL_Delay(unsigned ms) { while (ms--) { } }
