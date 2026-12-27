class Filter {
public:
    int run(int value) const { return value * 3; }
};

int process(int value)
{
    Filter filter;
    return filter.run(value) + 5;
}
