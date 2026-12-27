#include "app.h"
#include "hal.h"

void Log_Value(int value)
{
  printf("%d", value);
}

void Control_Step(void)
{
  WAIT_MS(1);
  Log_Value(2);
}
