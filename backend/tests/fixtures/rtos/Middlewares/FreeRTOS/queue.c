int xQueueSend(void *queue, const void *item, int wait) { return 1; }
int xQueueSendFromISR(void *queue, const void *item, int *woken) { return 1; }
