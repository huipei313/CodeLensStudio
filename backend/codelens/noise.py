"""Configurable noise reduction: classify files and functions that obscure the application logic."""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

CATEGORIES = {
    "vendor": "厂商驱动与第三方库",
    "middleware": "中间件与 RTOS 内核",
    "boilerplate": "启动与外设初始化样板",
    "generated": "构建与生成产物",
    "test": "测试代码",
    "library": "标准库与内建函数",
}


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    category: str
    target: str  # "path" (glob) or "function" (regular expression)
    pattern: str
    description: str = ""
    # Function rules only: "external" matches calls whose definition is not in user code, "any" always matches.
    scope: str = "external"

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "category": self.category,
            "target": self.target,
            "pattern": self.pattern,
            "description": self.description,
            "scope": self.scope,
        }


def _paths(category: str, prefix: str, patterns: dict[str, str]) -> list[Rule]:
    return [Rule(f"{prefix}-{key}", category, "path", pattern) for key, pattern in patterns.items()]


_LIBC = (
    r"^(?:v?s?n?printf|v?fprintf|puts|putchar|getchar|v?s?scanf|mem(?:cpy|move|set|cmp|chr)"
    r"|str(?:len|n?cpy|n?cat|n?cmp|chr|rchr|str|tok|tol|toul|tof|tod)|ato[ifl]|malloc|calloc|realloc|free|abort|exit"
    r"|assert|abs|labs|fabsf?|sqrtf?|sinf?|cosf?|tanf?|atan2?f?|powf?|expf?|log(?:10|2)?f?|floorf?|ceilf?|roundf?"
    r"|l?roundf?|fmodf?|f?min[fl]?|f?max[fl]?|isnanf?|isinff?|isfinite|qsort|bsearch|rand|srand|time|clock"
    r"|fopen|fclose|fread|fwrite|fseek|ftell|fflush|fgets|fputs|va_(?:start|end|arg|copy)|offsetof)$"
)
_PY_BUILTINS = (
    r"^(?:print|len|range|int|float|str|bool|bytes|bytearray|list|dict|set|tuple|frozenset|enumerate|zip|map|filter"
    r"|sorted|reversed|sum|min|max|abs|round|any|all|open|isinstance|issubclass|getattr|setattr|hasattr|type|super|repr"
    r"|iter|next|vars|dir|id|hash|format|input|ord|chr|hex|bin|oct|pow|divmod|callable"
    r"|append|extend|items|keys|values|get|pop|join|split|strip|startswith|endswith|replace|encode|decode|format"
    r"|lower|upper|update|copy|sort|index|count|insert|remove|clear|add|discard|setdefault|read|write|close)$"
)

DEFAULT_RULES: list[Rule] = [
    *_paths(
        "vendor",
        "vendor",
        {
            "drivers": "**/Drivers/**",
            "cmsis": "**/CMSIS/**",
            "hal": "**/*HAL_Driver/**",
            "stdperiph": "**/*StdPeriph*/**",
            "third-party": "**/third_party/**",
            "thirdparty": "**/thirdparty/**",
            "vendor": "**/vendor/**",
            "external": "**/external/**",
            "components": "**/managed_components/**",
        },
    ),
    *_paths(
        "middleware",
        "middleware",
        {
            "middlewares": "**/Middlewares/**",
            "freertos": "**/FreeRTOS/**",
            "freertos-kernel": "**/FreeRTOS-Kernel/**",
            "threadx": "**/ThreadX/**",
            "fatfs": "**/FatFs/**",
            "lwip": "**/lwip/**",
            "lvgl": "**/lvgl/**",
        },
    ),
    *_paths(
        "generated",
        "generated",
        {
            "build": "**/build/**",
            "dist": "**/dist/**",
            "debug": "**/Debug/**",
            "release": "**/Release/**",
            "cmake": "**/cmake-build-*/**",
            "generated": "**/generated/**",
            "nanopb": "**/*.pb.[ch]",
            "protobuf": "**/*_pb2*.py",
            "moc": "**/moc_*.cpp",
        },
    ),
    *_paths(
        "test",
        "test",
        {
            "tests": "**/tests/**",
            "test": "**/test/**",
            "prefix": "**/test_*.*",
            "suffix": "**/*_test.*",
        },
    ),
    *_paths(
        "boilerplate",
        "boilerplate",
        {
            "system": "**/system_*.[ch]",
            "startup": "**/startup_*.*",
            "syscalls": "**/syscalls.c",
            "sysmem": "**/sysmem.c",
            "msp": "**/*_hal_msp.c",
            "hal-conf": "**/*_hal_conf.h",
            "timebase": "**/*_hal_timebase*.c",
            "rte": "**/RTE/**",
            "core": "**/core_c[mars]*.h",
        },
    ),
    Rule("fn-cube-init", "boilerplate", "function", r"^MX_\w+_Init$", "图形化工具生成的外设初始化", "any"),
    Rule("fn-clock", "boilerplate", "function", r"^(?:SystemClock_Config|PeriphCommonClock_Config|SystemInit|SystemCoreClockUpdate)$", "系统时钟配置", "any"),
    Rule("fn-msp", "boilerplate", "function", r"^HAL_\w*Msp(?:De)?Init$", "HAL MSP 底层初始化", "any"),
    Rule("fn-assert", "boilerplate", "function", r"^(?:assert_failed|assert_param|configASSERT)$", "断言", "any"),
    Rule("fn-hal", "vendor", "function", r"^_*(?:HAL|LL)_", "HAL / LL 库调用"),
    Rule("fn-cmsis", "vendor", "function", r"^(?:__(?!main__|init__)[A-Za-z]\w*|NVIC_\w+|SCB_\w+|SysTick_Config|arm_\w+)$", "CMSIS 内核与 DSP 接口"),
    Rule("fn-rtos", "middleware", "function", r"^(?:[a-z]{1,3}(?:Task|Queue|Semaphore|Timer|EventGroup|StreamBuffer|MessageBuffer|Port)[A-Z]\w*|(?:task|port)[A-Z]{2}\w*|os[A-Z]\w+)$", "RTOS 接口"),
    Rule("fn-libc", "library", "function", _LIBC, "C 标准库"),
    Rule("fn-python", "library", "function", _PY_BUILTINS, "Python 内建函数与容器方法"),
]  # fmt: skip


@lru_cache(maxsize=512)
def compile_glob(pattern: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        elif pattern[i] == "[" and "]" in pattern[i + 1 :]:
            end = pattern.index("]", i + 1)
            out.append("[" + pattern[i + 1 : end].replace("\\", "\\\\").replace("^", "\\^") + "]")
            i = end + 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


class NoiseSettingsError(ValueError):
    pass


def default_settings() -> dict:
    return {"hidden_categories": list(CATEGORIES), "disabled_rules": [], "custom_rules": []}


def validate_settings(raw: dict) -> dict:
    hidden = [c for c in raw.get("hidden_categories", list(CATEGORIES)) if c in CATEGORIES]
    known = {rule.id for rule in DEFAULT_RULES}
    disabled = [r for r in raw.get("disabled_rules", []) if r in known]
    custom = []
    for index, item in enumerate(raw.get("custom_rules", [])):
        category, target = item.get("category"), item.get("target")
        pattern = str(item.get("pattern", "")).strip()
        if category not in CATEGORIES or target not in ("path", "function") or not pattern:
            raise NoiseSettingsError(f"第 {index + 1} 条自定义规则不完整")
        try:
            compile_glob(pattern) if target == "path" else re.compile(pattern)
        except re.error as error:
            raise NoiseSettingsError(f"第 {index + 1} 条自定义规则的表达式无效：{error}") from error
        custom.append(
            {
                "id": f"custom-{index + 1}",
                "category": category,
                "target": target,
                "pattern": pattern,
                "description": str(item.get("description", "")),
                "scope": "any",
            }
        )
    return {"hidden_categories": hidden, "disabled_rules": disabled, "custom_rules": custom}


class NoiseClassifier:
    """Classification is independent from visibility, so toggling a category never rebuilds the graph."""

    def __init__(self, settings: dict | None = None):
        settings = settings or default_settings()
        disabled = set(settings["disabled_rules"])
        rules = [Rule(**item) for item in settings["custom_rules"]]
        rules += [rule for rule in DEFAULT_RULES if rule.id not in disabled]
        self._path_rules = [(compile_glob(r.pattern), r) for r in rules if r.target == "path"]
        self._function_rules = [(re.compile(r.pattern), r) for r in rules if r.target == "function"]

    def file(self, path: str) -> Rule | None:
        return next((rule for regex, rule in self._path_rules if regex.match(path)), None)

    def function(self, name: str, external: bool) -> Rule | None:
        for regex, rule in self._function_rules:
            if (external or rule.scope == "any") and regex.search(name):
                return rule
        return None
