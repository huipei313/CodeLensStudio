#include "tasks.h"

static uint64_t s_total;
static uint32_t s_shared;
static volatile uint32_t s_safe;
QueueHandle_t g_queue;

static void SensorTask(void *argument)
{
  for (;;)
  {
    taskENTER_CRITICAL();
    s_shared++;
    taskEXIT_CRITICAL();
    if (s_total > 10) { Sensor_Report(s_safe); }
    vTaskDelay(10);
  }
}

void App_Start(void)
{
  xTaskCreate(SensorTask, "sensor", 128, NULL, 2, NULL);
}

int main(void)
{
  App_Start();
  vTaskStartScheduler();
  return 0;
}

void PORTB_Vector(void)
{
  int woken = 0;
  s_shared = 1;
  s_safe = 2;
  s_total += 3;
  xQueueSendFromISR(g_queue, &woken, &woken);
  Notify();
}

static void Notify(void)
{
  int value = 1;
  char *buffer = malloc(8);
  xQueueSend(g_queue, &value, 0);
}

ISR(TIMER1_OVF_vect)
{
  Notify();
}
