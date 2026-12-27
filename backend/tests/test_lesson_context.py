import json
import os

import pytest
from pydantic import ValidationError

from codelens import lesson_context
from codelens.errors import CodeLensError
from codelens.lesson_context import SliceSpec, build_context

from .conftest import FIXTURES, wait

IRQ = "Core/irq.c::TIM1_IRQHandler"


def _open(client, root):
    job = wait(client, client.post("/api/projects/local", json={"path": str(root)}))
    assert job["status"] == "done", job
    return job["project_id"]


def _context(client, pid, function=IRQ, **kwargs):
    studio = client.app.state.studio
    return build_context(studio.workspace(pid), studio.store, SliceSpec(function=function, **kwargs))


def test_uses_only_ordered_visible_functions_and_their_global_accesses(client, firmware_id):
    context = _context(client, firmware_id)
    assert context["interrupt"]
    assert [step["name"] for step in context["steps"]] == [
        "TIM1_IRQHandler",
        "HAL_TIM_PeriodElapsedCallback",
        "Control_Step",
        "Log_Value",
    ]
    steps = context["steps"]
    assert [step["parent"] for step in steps] == [None, "0", "0.0", "0.0.0"]
    assert [step["call_lines"] for step in steps] == [[], [8], [35], [12]]
    assert steps[1]["via"] == ["HAL_TIM_IRQHandler"]
    for step in steps:
        source = context["sources"][step["source"]]
        assert (source["file"], source["start"], source["end"]) == (step["file"], step["start"], step["end"])
        assert len(source["lines"]) == source["end"] - source["start"] + 1
        assert step["signature"] == source["lines"][0]
    variables = {item["name"]: item for item in context["globals"]}
    assert variables["g_ticks"]["read"] == variables["g_ticks"]["write"] == [31]
    assert variables["g_status.ready"]["volatile"] and variables["g_status.ready"]["write"] == [34]
    assert all("sides" not in v and "file" not in v for v in variables.values())
    payload = json.dumps(context)
    for unrelated in ("ADC_IRQHandler", "Report", "Drivers/", "tests/", "g_config = 5", str(FIXTURES)):
        assert unrelated not in payload
    assert _context(client, firmware_id) == context


def test_expanded_and_collapsed_branches_have_matching_source_sets(client, firmware_id):
    collapsed = _context(client, firmware_id, collapsed=["0"])
    assert len(collapsed["sources"]) == len(collapsed["steps"]) == 1
    assert "g_ticks" not in str(collapsed)
    shallow = _context(client, firmware_id, depth=1)
    assert len(shallow["sources"]) == 2
    assert "Core/control.c" not in str(shallow)
    expanded = _context(client, firmware_id, depth=1, expand=["0.0"])
    assert len(expanded["sources"]) == 4
    refolded = _context(client, firmware_id, depth=1, expand=["0.0"], collapsed=["0.0"])
    assert refolded["sources"] == shallow["sources"]


def test_svd_summary_is_limited_to_matched_registers(client):
    pid = _open(client, FIXTURES / "m2")
    root = "timer.c::main"
    assert _context(client, pid, root)["registers"] == []
    data = (FIXTURES / "m2" / "device.svd").read_bytes()
    assert client.post(f"/api/projects/{pid}/svd", content=data).status_code == 200
    context = _context(client, pid, root)
    (reg,) = context["registers"]
    (variable,) = context["globals"]
    assert variable["name"] == "TIMER0.CTRL" and variable["write"] == [10] and not variable["read"]
    assert (reg["name"], reg["peripheral"], reg["reset"]) == ("CTRL", "TIMER0", "0x2")
    fields = {f["name"]: f for f in reg["fields"]}
    assert fields["PENDING"]["modified"] == "oneToClear"
    assert fields["MODE"]["enums"][2]["value"] == "0x2"
    assert "TIMER1" not in str(context) and "STATUS" not in str(context)
    assert _context(client, pid, root, collapsed=["0"])["registers"] == []
    assert (
        _context(client, pid, "compare.cpp::process")["sources"][1]["lines"][0].strip().startswith("int run(")
    )


def test_python_module_and_nested_functions_do_not_send_the_whole_file(client, project_copy):
    (project_copy / "worker.py").write_text(
        "def work():\n    def private():\n        return 1234\n    return 2\n"
        "unrelated = 25\nwork()\nif __name__ == '__main__':\n    work()\nelse:\n    alt = 0\n",
        encoding="utf-8",
    )
    pid = _open(client, project_copy)
    for root in ("worker.py::<module>", "worker.py::__main__"):
        context = _context(client, pid, root)
        assert "work()" in str(context["sources"][0]["lines"])
        assert "return 2" in str(context)
        for unrelated in ("private", "1234", "unrelated", "alt = 0"):
            assert unrelated not in str(context)


def test_same_line_definitions_and_repeated_functions(client, project_copy):
    (project_copy / "adjacent.c").write_text(
        "int before(){return 1;} int inside(){return 2;} int after(){return 3;}\n"
        "int via(){return inside();}\nint caller(){return inside() + via();}\n",
        encoding="utf-8",
    )
    pid = _open(client, project_copy)
    context = _context(client, pid, "adjacent.c::caller")
    uses = [step for step in context["steps"] if step["name"] == "inside"]
    assert len(uses) == 2 and uses[0]["source"] == uses[1]["source"]
    assert context["sources"][uses[0]["source"]]["lines"] == ["int inside(){return 2;}"]
    assert "before" not in str(context) and "after" not in str(context)


def test_mark_macro_inference_and_filter_non_code_register_names(client, project_copy):
    (project_copy / "trigger.c").write_text(
        "#define ON_EVENT() dispatch()\n"
        "void dispatch(void) { TIMER0->CHANNEL[1].CFGB = 0; }\n"
        'void trigger(void) { /* TIMER1->CTRL */ puts("TIMER0->STATUS"); ON_EVENT(); }\n',
        encoding="utf-8",
    )
    pid = _open(client, project_copy)
    data = (FIXTURES / "m2" / "device.svd").read_bytes()
    assert client.post(f"/api/projects/{pid}/svd", content=data).status_code == 200
    context = _context(client, pid, "trigger.c::trigger")
    assert context["steps"][1]["inferred"] and context["steps"][1]["link"] == "macro"
    assert [reg["name"] for reg in context["registers"]] == ["CHANNEL[1].CFGB"]


def test_changed_or_missing_source_is_rejected_even_with_identical_stamp(client, project_copy):
    pid = _open(client, project_copy)
    path = project_copy / "Core" / "control.c"
    original = path.stat()
    path.write_bytes(path.read_bytes().replace(b"WAIT_MS(1)", b"WAIT_MS(2)"))
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
    with pytest.raises(CodeLensError, match="重新分析"):
        _context(client, pid)
    path.unlink()
    with pytest.raises(CodeLensError, match="重新分析"):
        _context(client, pid)
    assert len(_context(client, pid, collapsed=["0"])["steps"]) == 1


def test_untrusted_targets_and_oversize_requests_stay_local(client, firmware_id, monkeypatch):
    with pytest.raises(CodeLensError, match="函数不存在"):
        _context(client, firmware_id, "../file.c::main")
    for invalid in ({"depth": "1"}, {"depth": 21}, {"source": "code"}, {"expand": ["../control.c"]}):
        with pytest.raises(ValidationError):
            SliceSpec(function=IRQ, **invalid)
    monkeypatch.setattr(lesson_context, "MAX_CONTEXT_BYTES", 32)
    with pytest.raises(CodeLensError, match="收起") as exc:
        _context(client, firmware_id)
    assert exc.value.status == 413


def test_verbose_register_enums_are_trimmed_before_raising_413(client, monkeypatch):
    pid = _open(client, FIXTURES / "m2")
    root = "timer.c::main"
    data = (FIXTURES / "m2" / "device.svd").read_bytes()
    assert client.post(f"/api/projects/{pid}/svd", content=data).status_code == 200
    full = _context(client, pid, root)
    assert any(field["enums"] for reg in full["registers"] for field in reg["fields"])
    trimmed_copy = json.loads(json.dumps(full))
    for reg in trimmed_copy["registers"]:
        for field in reg["fields"]:
            field["enums"] = []
    full_size = lesson_context._compact_size(full)
    trimmed_size = lesson_context._compact_size(trimmed_copy)
    assert trimmed_size < full_size

    monkeypatch.setattr(lesson_context, "MAX_CONTEXT_BYTES", (trimmed_size + full_size) // 2)
    result = _context(client, pid, root)
    assert result["registers"]
    assert all(field["enums"] == [] for reg in result["registers"] for field in reg["fields"])
