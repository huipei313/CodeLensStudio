from pathlib import Path

import pytest

from codelens.audit import run_audit
from codelens.graph import ProjectGraph
from codelens.noise import CATEGORIES, NoiseClassifier
from codelens.parsing import extract_facts
from codelens.scanner import read_text, resolve_language, scan_directory
from codelens.slicer import build_slice

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> ProjectGraph:
    root = FIXTURES / name
    facts = {}
    for item in scan_directory(root).files:
        text = read_text(root, item.path)
        facts[item.path] = extract_facts(text, resolve_language(item.kind, text))
    return ProjectGraph(facts, NoiseClassifier())


@pytest.fixture(scope="module")
def firmware() -> ProjectGraph:
    return load("firmware")


def names(node: dict) -> list[str]:
    return [node["name"], *(n for child in node["children"] for n in names(child))]


def test_c_masking_keeps_lines_and_qualifiers():
    facts = extract_facts("__IO uint32_t tick;\n__weak void foo(void)\n{\n  bar();\n}\nISR(TIMER1_OVF_vect) { }\n", "c")
    assert (facts["globals"][0]["name"], facts["globals"][0]["volatile"]) == ("tick", True)
    foo, isr = facts["functions"]
    assert (foo["name"], foo["start"], foo["end"], foo["weak"]) == ("foo", 2, 5, True)
    assert (isr["name"], isr["isr"]) == ("TIMER1_OVF_vect", "macro")


def test_cpp_methods_resolve():
    text = "class A { public: void m() { n(); } void n(); };\nvoid A::n() { }\n"
    graph = ProjectGraph({"a.cpp": extract_facts(text, "cpp")}, NoiseClassifier())
    assert graph.functions["a.cpp::A::m"].edges[0].targets == ["a.cpp::A::n"]


def test_python_calls_cross_files():
    graph = load("pyapp")
    # Worker has no constructor of its own, so creating one is not a step.
    assert [e.targets for e in graph.functions["app.py::main"].edges] == [["worker.py::Worker.run"]]
    assert graph.functions["worker.py::Worker.run"].edges[0].targets == ["worker.py::Worker.step"]
    assert {graph.functions[e.function_id].name for e in graph.entries} == {"main", "__main__"}


def test_noise_and_entries(firmware):
    assert firmware.file_noise["Drivers/Vendor_HAL_Driver/hal_tim.c"].category == "vendor"
    assert firmware.file_noise["Core/main.c"] is None
    visible = {firmware.functions[e.function_id].name: e.kind for e in firmware.entries if e.noise is None}
    assert visible == {
        "main": "main",
        "TIM1_IRQHandler": "isr",
        "ADC_IRQHandler": "isr",
        "HAL_TIM_PeriodElapsedCallback": "callback",
    }


def test_slice_passes_through_hidden_hal(firmware):
    result = build_slice(firmware, "Core/irq.c::TIM1_IRQHandler", set(CATEGORIES))
    assert names(result["root"]) == ["TIM1_IRQHandler", "HAL_TIM_PeriodElapsedCallback", "Control_Step", "Log_Value"]
    callback = result["root"]["children"][0]
    assert callback["via"] == ["HAL_TIM_IRQHandler"]
    assert callback["children"][0]["guards"][0][:2] == ["if", "g_config"]
    assert callback["children"][0]["file"] == "Core/control.c"


def test_slice_shows_hal_and_drops_dead_code(firmware):
    shown = build_slice(firmware, "Core/irq.c::TIM1_IRQHandler", set())
    assert "HAL_TIM_IRQHandler" in names(shown["root"])
    adc = build_slice(firmware, "Core/irq.c::ADC_IRQHandler", set(CATEGORIES))["root"]
    assert [c["name"] for c in adc["children"]] == ["Control_Step"]
    assert adc["dead_calls"] == 1


def test_shared_variable_audit(firmware):
    found = {f["variable"]["name"]: f["rule"] for f in run_audit(firmware)["findings"] if "variable" in f}
    assert found == {"g_ticks": "shared-missing-volatile", "g_events": "shared-unprotected-rmw"}


def test_unsafe_calls_in_interrupt(firmware):
    found = {f["api"]: f for f in run_audit(firmware)["findings"] if f["rule"] == "isr-unsafe-call"}
    assert set(found) == {"HAL_Delay", "printf"}
    assert sorted(e["name"] for e in found["HAL_Delay"]["entries"]) == ["ADC_IRQHandler", "TIM1_IRQHandler"]
    assert [c["name"] for c in found["printf"]["chain"]][-2:] == ["Log_Value", "printf"]


# ---- interrupts that share driver callbacks --------------------------------------------------------


@pytest.fixture(scope="module")
def dma() -> ProjectGraph:
    return load("dma")


def slice_names(graph: ProjectGraph, function_id: str) -> list[str]:
    return names(build_slice(graph, function_id, set(CATEGORIES))["root"])


def test_dma_interrupts_reach_only_their_own_callback(dma):
    adc = build_slice(dma, "Core/main.c::DMA1_Channel1_IRQHandler", set(CATEGORIES))["root"]
    assert names(adc) == ["DMA1_Channel1_IRQHandler", "HAL_ADC_ConvCpltCallback", "Sample"]
    assert adc["children"][0]["inferred"] is True
    uart = slice_names(dma, "Core/main.c::DMA1_Channel2_IRQHandler")
    assert uart == ["DMA1_Channel2_IRQHandler", "HAL_UART_TxCpltCallback", "TxDone"]


def test_pointer_assignment_in_uncalled_library_code_is_ignored(dma):
    dispatcher = dma.functions["Drivers/Vendor_HAL_Driver/hal_drivers.c::HAL_DMA_IRQHandler"]
    targets = {dma.functions[t].name for e in dispatcher.edges for t in e.targets}
    assert targets == {"ADC_DMAConvCplt", "UART_DMATransmitCplt"}


def test_shared_callback_is_pruned_to_the_active_timer(dma):
    tim2 = build_slice(dma, "Core/main.c::TIM2_IRQHandler", set(CATEGORIES))["root"]
    assert names(tim2) == ["TIM2_IRQHandler", "HAL_TIM_PeriodElapsedCallback", "Blink"]
    assert tim2["children"][0]["excluded"] == ["!(htim->Instance == TIM2)"]
    assert slice_names(dma, "Core/main.c::TIM3_IRQHandler")[-1] == "Regulate"
    # Without knowing the interrupt, both branches stay visible.
    assert slice_names(dma, "Core/main.c::HAL_TIM_PeriodElapsedCallback")[1:] == ["Blink", "Regulate"]


def test_callback_triggers_distinguish_inference(dma):
    entries = {dma.functions[e.function_id].name: e for e in dma.entries if e.noise is None}
    assert entries["HAL_TIM_PeriodElapsedCallback"].triggered_by == [
        {"name": "TIM2_IRQHandler", "inferred": False},
        {"name": "TIM3_IRQHandler", "inferred": False},
    ]
    assert entries["HAL_ADC_ConvCpltCallback"].triggered_by == [{"name": "DMA1_Channel1_IRQHandler", "inferred": True}]


# ---- RTOS ------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rtos() -> ProjectGraph:
    return load("rtos")


def test_rtos_entries(rtos):
    visible = {rtos.functions[e.function_id].name: (e.kind, e.detail) for e in rtos.entries if e.noise is None}
    assert visible == {
        "main": ("main", "程序入口"),
        "SensorTask": ("task", "由 xTaskCreate 注册"),
        "PORTB_Vector": ("isr", "启动文件向量表"),
        "TIMER1_OVF_vect": ("isr", "ISR 宏"),
    }


def test_rtos_audit(rtos):
    findings = run_audit(rtos)["findings"]
    unsafe = {f["api"]: [e["name"] for e in f["entries"]] for f in findings if f["rule"] == "isr-unsafe-call"}
    assert set(unsafe) == {"malloc", "xQueueSend"}
    assert sorted(unsafe["xQueueSend"]) == ["PORTB_Vector", "TIMER1_OVF_vect"]
    shared = {f["variable"]["name"]: f["rule"] for f in findings if "variable" in f}
    # s_shared is always inside a critical section on the task side; s_safe is volatile and single-writer.
    assert shared == {"s_total": "shared-missing-volatile"}


def test_legacy_encoding_keeps_line_numbers(rtos):
    function = rtos.functions["App/sensor.c::Sensor_Report"]
    assert (function.facts["start"], function.facts["end"]) == (3, 5)
    assert "传感器上报" in function.facts["doc"]


def test_functional_audit_rules_and_false_positive_guards():
    source = """
    void Power_Control_Loop(int mode, int adc_raw, int den, int vref) {
        while (ADC1->SR & ADC_SR_EOC) {}
        while (SPI1->SR & SPI_SR_BSY) {
            if (--timeout == 0) break;
        }
        HAL_UART_Transmit(&huart1, buf, 4, 10);
        (void)HAL_UART_Transmit(&huart1, buf, 4, 10);
        if (HAL_SPI_Transmit(&hspi1, buf, 4, 10) != HAL_OK) {}
        int bad_ratio = adc_raw / den;
        int safe_const = adc_raw / 100;
        int safe_macro = adc_raw / PWM_PERIOD;
        int safe_cond = den != 0 ? adc_raw / den : 0;
        if (vref > 0) {
            int safe_if = adc_raw / vref;
            (void)safe_if;
        }
        switch (mode) {
            case 0: break;
            case 1: break;
        }
        switch (mode) {
            case 0: break;
            case 1: break;
            default: break;
        }
        (void)bad_ratio; (void)safe_const; (void)safe_macro; (void)safe_cond;
    }

    int Helper_Scale(int x) {
        if (x == 0) return 0;
        return 1000 / x;
    }
    """
    graph = ProjectGraph({"Core/power.c": extract_facts(source, "c")}, NoiseClassifier())
    report = run_audit(graph)
    assert report["checked_functions"] == 2
    functional = [f for f in report["findings"] if f["scope"] == "functional"]
    by_rule = {}
    for item in functional:
        by_rule.setdefault(item["rule"], []).append(item)

    assert len(by_rule["busy-wait-no-timeout"]) == 1
    assert "ADC1->SR" in by_rule["busy-wait-no-timeout"][0]["title"]
    assert len(by_rule["unchecked-status-call"]) == 1
    assert "HAL_UART_Transmit" in by_rule["unchecked-status-call"][0]["title"]
    assert len(by_rule["unguarded-division"]) == 1
    assert "den" in by_rule["unguarded-division"][0]["title"]
    assert len(by_rule["switch-missing-default"]) == 1
    assert "mode" in by_rule["switch-missing-default"][0]["title"]
    assert report["scopes"]["functional"] == 4


def test_functional_modules_view_groups_and_classifies_functions(firmware):
    from codelens import views

    mods = views.modules(firmware)
    by_file = {m["file"]: m for m in mods}
    # Entry points (main, TIM1_IRQHandler, ADC_IRQHandler, callback) must not appear under modules.
    all_names = {fn["name"] for m in mods for fn in m["functions"]}
    assert "main" not in all_names
    assert "TIM1_IRQHandler" not in all_names
    assert "Control_Step" in all_names
    assert "Log_Value" in all_names
    assert all(not fn["noise"] for m in mods for fn in m["functions"])
    control = next(fn for fn in by_file["Core/control.c"]["functions"] if fn["name"] == "Control_Step")
    assert control["role"] == "core"
    assert "isr" in control["sides"]


def test_java_parsing_call_graph_entries_audit_and_prompt():
    from codelens import lesson_schema, views

    helper_src = """
    package com.example.util;

    public class MathUtil {
        public static int ratio(int total, int count) {
            return total / count;
        }
    }
    """
    service_src = """
    package com.example.app;
    import com.example.util.MathUtil;

    /** Order workflow service. */
    public class OrderService implements Runnable {
        private final MathUtil util = new MathUtil();

        @GetMapping("/orders")
        public int handleOrder(int amount, int mode) {
            try {
                switch (mode) {
                    case 1: return MathUtil.ratio(amount, mode);
                    case 2: return 2;
                }
            } catch (Exception e) {
            }
            return compute(amount);
        }

        private int compute(int value) {
            if (value == 0) {
                return 0;
            }
            return 100 / value;
        }

        @Scheduled(fixedRate = 5000)
        public void refresh() {
            this.compute(4);
        }

        @Override
        public void run() {
            this.handleOrder(10, 1);
        }

        public static void main(String[] args) {
            new OrderService().handleOrder(10, 1);
        }
    }
    """
    facts = {
        "src/com/example/util/MathUtil.java": extract_facts(helper_src, "java"),
        "src/com/example/app/OrderService.java": extract_facts(service_src, "java"),
    }
    graph = ProjectGraph(facts, NoiseClassifier())
    entries = {graph.functions[e.function_id].name: e.kind for e in graph.entries if e.noise is None}
    assert entries == {
        "main": "main",
        "handleOrder": "command",
        "refresh": "timer",
        "run": "task",
    }
    handle = graph.functions["src/com/example/app/OrderService.java::OrderService.handleOrder"]
    targets = {t for e in handle.edges for t in e.targets}
    assert "src/com/example/util/MathUtil.java::MathUtil.ratio" in targets
    assert "src/com/example/app/OrderService.java::OrderService.compute" in targets

    mods = views.modules(graph)
    mod_names = {fn["name"] for m in mods for fn in m["functions"]}
    assert {"ratio", "compute"} <= mod_names
    assert "main" not in mod_names

    report = run_audit(graph)
    rules = {f["rule"] for f in report["findings"] if f["scope"] == "functional"}
    assert {"empty-catch-block", "switch-missing-default", "unguarded-division"} <= rules
    assert not any("compute" in f["title"] and f["rule"] == "unguarded-division" for f in report["findings"])

    prompt = lesson_schema.system_prompt({"sources": [{"file": "OrderService.java"}], "registers": []}, "engineering")
    assert "通用软件" in prompt and "寄存器" not in prompt
