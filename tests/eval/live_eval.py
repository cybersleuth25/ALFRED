"""Opt-in live eval: sends the LLM-path cases from cases.json to the real Groq models.

Not collected by pytest (no test_ prefix). Needs GROQ_API_KEY and costs API calls:

    venv\\Scripts\\python tests\\eval\\live_eval.py               # chit_chat, background_speech, agent
    venv\\Scripts\\python tests\\eval\\live_eval.py --cat agent   # one category
    venv\\Scripts\\python tests\\eval\\live_eval.py --all-llm     # every case that reaches the LLM

Tools are always intercepted (nothing runs on this PC) and memory is stubbed (nothing
is written to alfred_memory.db). A case is routed wrongly when:
  background_speech  the LLM answered instead of "[IGNORE]", or asked for a tool
  chit_chat          the LLM asked for a tool, or ignored the user
  agent / llm_tools  the agent didn't ask for one of the expected tools
Cases a deterministic fast path answers are reported as skipped.
Exit status is 1 when any case is routed wrongly.
"""
import argparse
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [ROOT, HERE]

os.environ["ALFRED_LEARN_FACTS"] = "false"
import eval_harness  # noqa: E402

DEFAULT_CATS = ("chit_chat", "background_speech", "agent")


class Patcher:
    """The two monkeypatch methods eval_harness.install needs, with undo."""

    def __init__(self):
        self._undo = []

    def setattr(self, obj, name, value):
        missing = object()
        old = getattr(obj, name, missing)
        self._undo.append(lambda: delattr(obj, name) if old is missing else setattr(obj, name, old))
        setattr(obj, name, value)

    def setitem(self, mapping, key, value):
        missing = object()
        old = mapping.get(key, missing)
        self._undo.append(lambda: mapping.pop(key, None) if old is missing else mapping.__setitem__(key, old))
        mapping[key] = value

    def undo(self):
        while self._undo:
            self._undo.pop()()


def _stub_memory(patcher):
    import memory_engine
    for name, value in [("search_memories", lambda *a, **k: []), ("get_user_facts", lambda *a, **k: []),
                        ("get_pending_tasks", lambda *a, **k: []), ("save_conversation_turn", lambda *a, **k: None),
                        ("store_memory", lambda *a, **k: None), ("get_all_routines", lambda *a, **k: [])]:
        patcher.setattr(memory_engine, name, value)
    kg = types.ModuleType("knowledge_graph")
    kg.query_knowledge_summary = lambda prompt: ""
    kg.extract_and_link_from_text = lambda text: None
    patcher.setitem(sys.modules, "knowledge_graph", kg)


def judge(case, rec):
    """(verdict, detail): verdict is 'ok', 'WRONG' or 'skipped'."""
    path = rec.routes[-1] if rec.routes else "none"
    tools = [name for name, _ in rec.calls]
    detail = f"path={path} tools={tools or '-'} reply={(rec.reply or '')[:70]!r}"
    if path not in ("chat", "agent"):
        return "skipped", f"fast path {eval_harness.outcome_of(rec)}"
    if case.get("llm_tools"):
        return ("ok" if set(tools) & set(case["llm_tools"]) else "WRONG"), detail
    if case["cat"] == "background_speech":
        return ("ok" if not tools and (rec.reply or "").strip() == "[IGNORE]" else "WRONG"), detail
    if case["expect"] == "none" or case["cat"] == "chit_chat":
        return ("ok" if not tools and (rec.reply or "").strip() != "[IGNORE]" else "WRONG"), detail
    return "ok", detail


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cat", action="append", help="category to run (repeatable)")
    parser.add_argument("--all-llm", action="store_true", help="every case expected to reach the chat/agent path")
    args = parser.parse_args()

    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if not os.getenv("GROQ_API_KEY"):
        sys.exit("GROQ_API_KEY is not set; live_eval talks to the real Groq models.")

    cases = eval_harness.load_cases()
    if args.all_llm:
        cases = [c for c in cases if c["expect"] in ("none", "route:chat", "route:agent")]
    else:
        cats = set(args.cat or DEFAULT_CATS)
        cases = [c for c in cases if c["cat"] in cats]

    patcher = Patcher()
    try:
        _stub_memory(patcher)
        rec = eval_harness.install(patcher, mock_llm=False)
        counts = {"ok": 0, "WRONG": 0, "skipped": 0}
        wrong = []
        for case in cases:
            eval_harness.run_case(case, rec)
            verdict, detail = judge(case, rec)
            counts[verdict] += 1
            print(f"[{verdict:>7}] {case['id']:<12} {case['text']!r}\n{'':>10}{detail}")
            if verdict == "WRONG":
                wrong.append(case["id"])
    finally:
        patcher.undo()

    judged = counts["ok"] + counts["WRONG"]
    print(f"\n{counts['ok']}/{judged} routed correctly by the LLM, {counts['skipped']} answered by fast paths")
    if wrong:
        print("Routed wrongly: " + ", ".join(wrong))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
