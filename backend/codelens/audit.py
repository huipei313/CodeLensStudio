"""Deterministic interrupt-safety checks built on the call graph."""

from __future__ import annotations

import re
from collections import defaultdict, deque
from dataclasses import dataclass

from .graph import ISR_KINDS, Entry, ProjectGraph, Variable

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass(frozen=True, slots=True)
class UnsafeApi:
    pattern: re.Pattern[str]
    category: str
    severity: str
    reason: str
    suggestion: str


def _api(pattern: str, category: str, severity: str, reason: str, suggestion: str) -> UnsafeApi:
    return UnsafeApi(re.compile(pattern), category, severity, reason, suggestion)


UNSAFE_APIS = [
    _api(r"\w*(?:FromISR|FROM_ISR|_ISR)$", "safe", "", "", ""),
    _api(
        r"^(?:HAL_Delay|LL_mDelay|delay|delay_?(?:ms|us)|Delay_?(?:ms|us)|sleep_(?:ms|us)|osDelay(?:Until)?|vTaskDelay(?:Until)?|xTaskDelayUntil|k_(?:sleep|msleep)|rt_thread_m?delay|tx_thread_sleep|usleep|sleep)$",
        "delay", "high",
        "延时函数会长时间占用中断；依赖系统节拍的延时在节拍中断优先级不足时会永久死等。",
        "在中断里只置标志或启动定时器，把延时逻辑移到主循环或任务。",
    ),
    _api(
        r"^(?:malloc|calloc|realloc|free|new|delete|pvPortMalloc|vPortFree|pvPortCalloc|k_malloc|k_free|rt_malloc|rt_free)$",
        "heap", "high",
        "堆分配器不可重入且耗时不确定，中断打断主循环中的分配过程会破坏堆。",
        "改用静态缓冲区或预分配的内存池。",
    ),
    _api(
        r"^(?:v?printf|v?fprintf|puts|putchar|fputs|fputc|fwrite|v?scanf|getchar|fopen|fclose|fflush)$",
        "stdio", "high",
        "标准输入输出不可重入，重定向到串口后通常是阻塞发送。",
        "在中断里把数据写入环形缓冲区，由主循环或 DMA 输出。",
    ),
    _api(
        r"^v?sn?printf$",
        "stdio", "medium",
        "格式化函数耗时长、占用栈多，部分 C 库实现还会调用堆分配。",
        "在中断里只保存原始数值，把格式化移到主循环。",
    ),
    _api(
        r"^(?:xQueue(?:Send|SendToBack|SendToFront|Receive|Peek|Overwrite|Reset)|uxQueueMessagesWaiting|xSemaphore(?:Take|Give|TakeRecursive|GiveRecursive)|xTaskNotify(?:Give|Wait)?|ulTaskNotifyTake|xEventGroup(?:SetBits|WaitBits|ClearBits|Sync)|vTask(?:Suspend|Resume|Delete|SuspendAll)|xTaskResumeAll|xTaskCreate(?:Static)?|xTimer(?:Start|Stop|Reset|ChangePeriod|Delete)|x(?:Stream|Message)Buffer(?:Send|Receive)|taskENTER_CRITICAL|taskEXIT_CRITICAL|taskYIELD|portYIELD)$",
        "rtos", "high",
        "该 FreeRTOS 接口只能在任务上下文使用，在中断中调用会破坏调度器状态或触发断言。",
        "改用对应的 FromISR 版本，并在退出中断前调用 portYIELD_FROM_ISR。",
    ),
    _api(
        r"^(?:osMutex(?:Acquire|Release|Wait)|osKernel(?:Lock|Unlock)|osThread(?:New|Yield|Terminate|Suspend|Resume|Join)|pthread_mutex_lock|k_mutex_lock|rt_mutex_take|rt_sem_take|tx_mutex_get)$",
        "rtos", "high",
        "该接口可能使当前上下文进入等待，中断中没有可供挂起的任务。",
        "改用中断安全的事件标志或信号量释放接口通知任务处理。",
    ),
    _api(
        r"^HAL_(?:UART|USART|LPUART|SPI|I2C|FMPI2C|SMBUS|I2S|SAI|CAN|QSPI|OSPI|SD|MMC|NAND|IRDA|SMARTCARD)\w*?_(?:Transmit|Receive|TransmitReceive|Read|Write|ReadBlocks|WriteBlocks|IsDeviceReady|Command)$",
        "polling", "medium",
        "轮询方式的外设收发会在中断内等待总线，直到完成或超时。",
        "改用对应的 _IT 或 _DMA 接口。",
    ),
    _api(
        r"^HAL_\w+_PollFor\w+$",
        "polling", "medium",
        "轮询等待会在中断内忙等，直到事件发生或超时。",
        "改用中断或 DMA 完成回调。",
    ),
    _api(
        r"^HAL_FLASH(?:Ex)?_(?:Program|Erase)$|^FLASH_(?:Program\w*|Erase\w*)$",
        "polling", "medium",
        "Flash 擦写耗时为毫秒级，期间总线可能停顿。",
        "在中断里只置请求标志，由主循环执行擦写。",
    ),
]  # fmt: skip


def unsafe_api(name: str) -> UnsafeApi | None:
    for api in UNSAFE_APIS:
        if api.pattern.search(name):
            return None if api.category == "safe" else api
    return None


def run_audit(graph: ProjectGraph) -> dict:
    isr_entries = [
        e
        for e in graph.entries
        if e.noise is None and e.kind in ISR_KINDS and not (e.kind == "callback" and e.triggered_by)
    ]
    thread_entries = [e for e in graph.entries if e.noise is None and e.kind in ("main", "task", "timer")]
    findings = _shared_variables(graph, isr_entries, thread_entries) + _unsafe_calls(graph, isr_entries)
    findings.sort(key=lambda f: (SEVERITY_ORDER[f["severity"]], f["rule"], f["file"], f["line"]))
    for index, finding in enumerate(findings):
        finding["id"] = f"F{index + 1:03d}"
    counts = {level: sum(f["severity"] == level for f in findings) for level in SEVERITY_ORDER}
    return {
        "findings": findings,
        "counts": counts,
        "isr_entries": len(isr_entries),
        "thread_entries": len(thread_entries),
    }


# ---- shared variables ------------------------------------------------------------------------------


def _shared_variables(graph: ProjectGraph, isrs: list[Entry], threads: list[Entry]) -> list[dict]:
    isr_reach = {e.function_id: graph.reach(e.function_id, True) for e in isrs}
    thread_reach = {e.function_id: graph.reach(e.function_id, False) for e in threads}
    findings = []
    for variable in graph.variables.values():
        facts = variable.facts
        if variable.noise is not None or facts["const"] or graph.files[variable.file]["language"] == "python":
            continue
        if re.search(r"\batomic|_Atomic", facts["type"]):
            continue
        by_path: dict[str, list[dict]] = defaultdict(list)
        for function_id, access in variable.accesses:
            function = graph.functions[function_id]
            if function.noise is not None or access.get("dead") or access["rw"] == "addr":
                continue
            by_path[access.get("path", "")].extend(
                _contextualise(graph, function_id, access, isr_reach, thread_reach)
            )
        for path in sorted(by_path):
            # Accessing the whole struct also touches each of its fields.
            related = by_path[path] + (by_path.get("", []) if path else [])
            if finding := _judge(graph, variable, path, related):
                findings.append(finding)
    return findings


def _entry(graph: ProjectGraph, function_id: str, inferred: bool) -> dict:
    return {"function": function_id, "name": graph.functions[function_id].name, "inferred": inferred}


def _contextualise(
    graph: ProjectGraph, function_id: str, access: dict, isr_reach: dict, thread_reach: dict
) -> list[dict]:
    function = graph.functions[function_id]
    base = {
        "function": function_id,
        "name": function.name,
        "file": function.file,
        "line": access["line"],
        "rw": access["rw"],
    }
    found = []
    entries = [
        _entry(graph, entry_id, reached[function_id].inferred)
        for entry_id, reached in isr_reach.items()
        if function_id in reached
    ]
    if entries:
        protected = bool(access.get("critical"))
        found.append({**base, "context": "isr", "entries": entries, "phase": "run", "protected": protected})
    for entry_id, reached in thread_reach.items():
        state = reached.get(function_id)
        if state is None:
            continue
        phases, unprotected = state.phases, state.unprotected
        if entry_id == function_id and "init" in phases:
            phases = unprotected = {"run"} if access.get("loop") else {"init"}
        for phase in sorted(phases):
            found.append(
                {
                    **base,
                    "context": "thread",
                    "entries": [_entry(graph, entry_id, state.inferred)],
                    "phase": phase,
                    "protected": bool(access.get("critical")) or phase not in unprotected,
                }
            )
    return found


def _judge(graph: ProjectGraph, variable: Variable, path: str, accesses: list[dict]) -> dict | None:
    isr = [a for a in accesses if a["context"] == "isr"]
    thread = [a for a in accesses if a["context"] == "thread"]
    if not isr or not thread:
        return None
    isr_writes = [a for a in isr if "w" in a["rw"]]
    # Values written once before the main loop starts and only read afterwards are configuration.
    thread_writes = [a for a in thread if "w" in a["rw"] and a["phase"] == "run"]
    if not isr_writes and not thread_writes:
        return None
    relevant = thread if isr_writes else thread_writes
    if isr_writes and all("w" in a["rw"] and a["rw"] != "rw" and a["phase"] == "init" for a in thread):
        return None
    exposed = [a for a in relevant if not a["protected"]]
    if not exposed:
        return None

    info = graph.field_info(variable, path)
    label = variable.facts["name"] + (f".{path}" if path else "")
    common = {
        "file": variable.file,
        "line": variable.facts["line"],
        "variable": {
            "id": variable.id,
            "name": label,
            "type": info["type"],
            "volatile": info["volatile"],
            "file": variable.file,
            "line": variable.facts["line"],
        },
        "isr_accesses": _unique(isr),
        "thread_accesses": _unique(thread),
        "inferred": all(e["inferred"] for a in (isr_writes or isr) for e in a["entries"]),
    }
    if not info["volatile"] and info["resolved"]:
        severity = "high" if isr_writes and any("r" in a["rw"] for a in exposed) else "medium"
        direction = "中断写、主循环侧读写" if isr_writes else "主循环侧写、中断读"
        return {
            "rule": "shared-missing-volatile",
            "severity": severity,
            "title": f"{label} 跨上下文共享但缺少 volatile",
            "message": f"{direction}，声明没有 volatile，主循环侧也存在未受临界区保护的访问。"
            "编译器可能把它缓存在寄存器中，导致读到旧值。",
            "suggestion": "为声明加上 volatile；如果是多字段或读改写操作，还需要用临界区保护。",
            **common,
        }
    compound = [a for a in exposed if a["rw"] == "rw" and a["phase"] == "run"]
    if isr_writes and compound:
        return {
            "rule": "shared-unprotected-rmw",
            "severity": "medium",
            "title": f"{label} 的读改写可能被中断打断",
            "message": "主循环侧对它做读改写，同时中断也会写入。volatile 不保证原子性，"
            "中断恰好发生在读与写之间时，中断写入的值会丢失。",
            "suggestion": "用临界区包住这次读改写，或改为单一写者。",
            **common, "thread_accesses": _unique(compound),
        }
    if re.search(r"\b(?:u?int64_t|double|long\s+long)\b", info["type"]) and not info["type"].endswith("*"):
        return {
            "rule": "shared-torn-access",
            "severity": "medium",
            "title": f"{label} 是 64 位变量，访问不是原子的",
            "message": "32 位内核需要两次总线访问才能读写 64 位变量，被中断打断时会得到新旧各半的值。",
            "suggestion": "在主循环侧用临界区保护这次访问，或读取两次并比较。",
            **common,
        }
    return None


def _unique(accesses: list[dict]) -> list[dict]:
    merged: dict[tuple, dict] = {}
    for access in accesses:
        key = (access["function"], access["line"], access["rw"], access["phase"])
        if key in merged:
            known = {e["function"] for e in merged[key]["entries"]}
            merged[key]["entries"] = merged[key]["entries"] + [
                e for e in access["entries"] if e["function"] not in known
            ]
            merged[key]["protected"] = merged[key]["protected"] and access["protected"]
        else:
            merged[key] = dict(access)
    return sorted(merged.values(), key=lambda a: (a["file"], a["line"], a["rw"], a["phase"]))


# ---- unsafe calls ----------------------------------------------------------------------------------


def _unsafe_calls(graph: ProjectGraph, isrs: list[Entry]) -> list[dict]:
    findings: dict[tuple, dict] = {}
    for entry in isrs:
        start = (entry.function_id, None)
        parents: dict[tuple, tuple[tuple, int, bool] | None] = {start: None}
        # Paths made of direct calls are explored before any path that relies on inference.
        certain, guessed = deque([(start, None)]), deque()
        while certain or guessed:
            state, parent = certain.popleft() if certain else guessed.popleft()
            if state != start:
                if state in parents:
                    continue
                parents[state] = parent
            function_id, handle = state
            function = graph.functions[function_id]
            for edge in function.edges:
                if edge.call.get("dead") or graph.excluded_guard(function, edge, handle):
                    continue
                api = unsafe_api(edge.callee) if edge.link != "indirect" else None
                if api is not None:
                    _record_unsafe(graph, findings, entry, state, edge, api, parents)
                    continue
                for target in graph.successors(function, edge, handle):
                    inferred = edge.inferred or bool(parent and parent[2])
                    queue = guessed if inferred else certain
                    queue.append((target, (state, edge.call["line"], inferred)))
    return list(findings.values())


def _record_unsafe(graph, findings, entry, state, edge, api, parents) -> None:
    function = graph.functions[state[0]]
    if function.noise is not None:
        return
    chain = [{"name": edge.callee, "function": None, "file": function.file, "line": edge.call["line"]}]
    inferred = bool(parents[state] and parents[state][2])
    current = state
    while current is not None:
        node = graph.functions[current[0]]
        parent = parents[current]
        site = (graph.functions[parent[0][0]].file, parent[1]) if parent else (node.file, node.facts["start"])
        chain.append({"name": node.name, "function": node.id, "file": site[0], "line": site[1]})
        current = parent[0] if parent else None
    chain.reverse()

    origin = _entry(graph, entry.function_id, inferred)
    key = (function.id, edge.call["line"], edge.callee)
    if known := findings.get(key):
        if all(e["function"] != origin["function"] for e in known["entries"]):
            known["entries"].append(origin)
        if known["inferred"] and not inferred:
            known["chain"], known["inferred"] = chain, False
        return
    via = f"（经宏 {edge.via_macro}）" if edge.via_macro else ""
    findings[key] = {
        "rule": "isr-unsafe-call",
        "severity": api.severity,
        "title": f"中断上下文调用 {edge.callee}{via}",
        "message": api.reason,
        "suggestion": api.suggestion,
        "file": function.file,
        "line": edge.call["line"],
        "api": edge.callee,
        "category": api.category,
        "function": function.id,
        "entries": [origin],
        "chain": chain,
        "inferred": inferred,
    }
