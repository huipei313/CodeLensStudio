LIMIT = 3

class Worker:
    def run(self):
        return self.step()

    def step(self):
        return LIMIT
