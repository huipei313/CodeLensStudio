#include "hal.h"

__weak void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim) { (void)htim; }
__weak void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc) { (void)hadc; }
__weak void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart) { (void)huart; }

void HAL_DMA_IRQHandler(DMA_HandleTypeDef *hdma) { hdma->XferCpltCallback(hdma); }
void HAL_TIM_IRQHandler(TIM_HandleTypeDef *htim) { HAL_TIM_PeriodElapsedCallback(htim); }

void TIM_DMAPeriodElapsedCplt(DMA_HandleTypeDef *hdma)
{
  TIM_HandleTypeDef *htim = (TIM_HandleTypeDef *)hdma->Parent;
  HAL_TIM_PeriodElapsedCallback(htim);
}
static void ADC_DMAConvCplt(DMA_HandleTypeDef *hdma)
{
  HAL_ADC_ConvCpltCallback((ADC_HandleTypeDef *)hdma->Parent);
}
static void UART_DMATransmitCplt(DMA_HandleTypeDef *hdma)
{
  HAL_UART_TxCpltCallback((UART_HandleTypeDef *)hdma->Parent);
}

void HAL_TIM_Base_Start_DMA(TIM_HandleTypeDef *htim) { htim->hdma->XferCpltCallback = TIM_DMAPeriodElapsedCplt; }
void HAL_ADC_Start_DMA(ADC_HandleTypeDef *hadc) { hadc->DMA_Handle->XferCpltCallback = ADC_DMAConvCplt; }
void HAL_UART_Transmit_DMA(UART_HandleTypeDef *huart) { huart->hdmatx->XferCpltCallback = UART_DMATransmitCplt; }
