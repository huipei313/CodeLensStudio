typedef struct { int Instance; } TIM_HandleTypeDef;
void HAL_Init(void);
void HAL_Delay(unsigned ms);
void HAL_TIM_IRQHandler(TIM_HandleTypeDef *htim);
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim);
