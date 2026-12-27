typedef struct {
    volatile unsigned CTRL;
    volatile unsigned STATUS;
} Timer;

extern Timer *TIMER0;

void start_timer(unsigned mode)
{
    TIMER0->CTRL = (mode << 1) | 1u;
}

int main(void)
{
    start_timer(2);
    return 0;
}
