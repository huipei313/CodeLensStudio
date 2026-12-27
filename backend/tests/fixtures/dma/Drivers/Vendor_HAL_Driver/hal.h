#ifndef HAL_H
#define HAL_H
typedef struct __DMA { void *Instance; void *Parent; void (*XferCpltCallback)(struct __DMA *hdma); } DMA_HandleTypeDef;
typedef struct { void *Instance; DMA_HandleTypeDef *hdma; } TIM_HandleTypeDef;
typedef struct { void *Instance; DMA_HandleTypeDef *DMA_Handle; } ADC_HandleTypeDef;
typedef struct { void *Instance; DMA_HandleTypeDef *hdmatx; } UART_HandleTypeDef;
#define TIM2 ((void *)0x1)
#define TIM3 ((void *)0x2)
#define __HAL_LINKDMA(__HANDLE__, __PPP_DMA_FIELD__, __DMA_HANDLE__) \
  do { (__HANDLE__)->__PPP_DMA_FIELD__ = &(__DMA_HANDLE__); (__DMA_HANDLE__).Parent = (__HANDLE__); } while (0)
void HAL_DMA_IRQHandler(DMA_HandleTypeDef *hdma);
void HAL_TIM_IRQHandler(TIM_HandleTypeDef *htim);
void HAL_TIM_Base_Start_DMA(TIM_HandleTypeDef *htim);
void HAL_ADC_Start_DMA(ADC_HandleTypeDef *hadc);
void HAL_UART_Transmit_DMA(UART_HandleTypeDef *huart);
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim);
void HAL_ADC_ConvCpltCallback(ADC_HandleTypeDef *hadc);
void HAL_UART_TxCpltCallback(UART_HandleTypeDef *huart);
#endif
