#include "hal.h"

TIM_HandleTypeDef htim2, htim3;
ADC_HandleTypeDef hadc1;
UART_HandleTypeDef huart1;
DMA_HandleTypeDef hdma_adc1, hdma_usart1_tx;

static void Sample(void) { }
static void Blink(void) { }
static void Regulate(void) { }
static void TxDone(void) { }

void HAL_ADC_MspInit(ADC_HandleTypeDef *adcHandle) { __HAL_LINKDMA(adcHandle, DMA_Handle, hdma_adc1); }
void HAL_UART_MspInit(UART_HandleTypeDef *uartHandle) { __HAL_LINKDMA(uartHandle, hdmatx, hdma_usart1_tx); }

int main(void)
{
  htim2.Instance = TIM2;
  htim3.Instance = TIM3;
  HAL_ADC_Start_DMA(&hadc1);
  HAL_UART_Transmit_DMA(&huart1);
  while (1) { }
}

void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  if (htim->Instance == TIM2) { Blink(); }
  else { Regulate(); }
}
void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc) { Sample(); }
void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart) { TxDone(); }

void TIM2_IRQHandler(void) { HAL_TIM_IRQHandler(&htim2); }
void TIM3_IRQHandler(void) { HAL_TIM_IRQHandler(&htim3); }
void DMA1_Channel1_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_adc1); }
void DMA1_Channel2_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_usart1_tx); }
