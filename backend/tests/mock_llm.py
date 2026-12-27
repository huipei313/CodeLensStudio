"""Loopback Chat Completions fixture for the synthetic firmware interrupt slice."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TICK = {"file": "Core/main.c", "line": 31}
READY = {"file": "Core/main.c", "line": 34}


def example(task: dict) -> dict:
    match task["mode"]:
        case "blank":
            return {
                "blanks": [
                    {"at": TICK, "hint": "累计本次中断次数。"},
                    {"at": READY, "hint": "通知主循环数据已经就绪。"},
                ]
            }
        case "trace":
            return {
                "scenario": "回调开始前 g_ticks 为 7，ready 为 0，无并发写入。执行一次回调。",
                "checkpoints": [
                    {"at": TICK, "variable": "g_ticks", "expected": "8", "reason": "自增一次。"},
                    {"at": READY, "variable": "g_status.ready", "expected": "1", "reason": "写入就绪标志。"},
                ],
            }
        case "grade":
            exercise = task["exercise"]
            points = exercise.get("blanks") or exercise["checkpoints"]
            return {
                "reviews": [
                    {"at": point["at"], "verdict": "correct", "feedback": "状态变化符合该语句的语义。"}
                    for point in points
                ]
            }
        case "engineering":
            title, detail = (
                "并发可见性",
                "g_ticks 的读改写跨越多条指令。需要结合主循环的读取方式核对可见性，volatile 本身不保证原子性。",
            )
        case "why":
            title, detail = (
                "删除自增的后果",
                "中断仍触发，但计数不变。若主循环依据计数判断超时，可能一直等不到阈值。",
            )
        case _:
            title, detail = (
                "从中断到状态更新",
                "每次回调把计数加一，然后置位就绪标志。主循环可以据此判断是否有新数据。",
            )
    return {"sections": [{"title": title, "detail": detail, "refs": [task.get("target", TICK), READY]}]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Local mock")

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        auth = self.headers.get("Authorization", "")
        self.server.calls.append((self.path, payload, auth == self.server.expected_auth))
        if self.server.responses:
            status, reply = self.server.responses.pop(0)
        else:
            status, reply = 200, example(json.loads(payload["messages"][1]["content"]))
        if status == 200:
            content = reply if isinstance(reply, str) else json.dumps(reply)
            reply = {"choices": [{"message": {"content": content}}]}
        body = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class MockLLM(ThreadingHTTPServer):
    def __init__(self, port=0):
        super().__init__(("127.0.0.1", port), Handler)
        self.calls = []
        self.responses = []
        self.expected_auth = ""
        self.base = f"http://127.0.0.1:{self.server_port}/v1"


if __name__ == "__main__":
    with MockLLM(18776) as service:
        service.serve_forever()
