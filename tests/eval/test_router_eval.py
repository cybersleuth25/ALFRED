"""Deterministic router eval: every transcript in cases.json goes through stt_guard and
llm_engine.generate_response with tools and the LLM mocked, and must land on its
expected route. A per-category pass rate is printed at the end of the run
(see conftest.py); xfail cases count as failures there.

Run just this suite:  venv\\Scripts\\python -m pytest tests/eval -q
"""
from collections import defaultdict

import pytest

import eval_harness as harness

CASES = harness.load_cases()
RESULTS = defaultdict(lambda: [0, 0, 0])  # category -> [passed, total, xfailed]


def _param(case):
    marks = [pytest.mark.xfail(reason=case["xfail"], strict=True)] if case.get("xfail") else []
    return pytest.param(case, id=case["id"], marks=marks)


@pytest.fixture
def recorder(monkeypatch):
    return harness.install(monkeypatch)


@pytest.mark.parametrize("case", [_param(c) for c in CASES])
def test_route(case, recorder):
    harness.run_case(case, recorder)
    ok, actual = harness.matches(case, recorder)
    stats = RESULTS[case["cat"]]
    stats[0] += ok
    stats[1] += 1
    stats[2] += bool(case.get("xfail"))
    assert ok, f"{case['text']!r}: expected {case['expect']} {case.get('args') or ''}, got {actual}"


def test_case_file_covers_required_categories():
    cats = {c["cat"] for c in CASES}
    required = {"music", "music_hinglish", "calendar", "os_control", "developer", "reminders",
                "osint_market", "persona", "focus", "confirmation", "whisper_noise",
                "chit_chat", "background_speech", "stt_guard"}
    assert required <= cats, required - cats
    assert len(CASES) >= 150
