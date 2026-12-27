float scale_float(float input, float gain)
{
    float result = input * gain;
    return result + 0.25f;
}

int scale_fixed(int input, int gain)
{
    int result = input * gain;
    return (result >> 15) + 8192;
}
