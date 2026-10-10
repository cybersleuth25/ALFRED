import sys


def pytest_terminal_summary(terminalreporter):
    module = sys.modules.get("test_router_eval")
    results = getattr(module, "RESULTS", None)
    if not results:
        return
    tr = terminalreporter
    tr.section("router eval: pass rate by category")
    total_ok = total = 0
    for cat in sorted(results):
        ok, n, xfailed = results[cat]
        total_ok += ok
        total += n
        note = f"  ({xfailed} known xfail)" if xfailed else ""
        tr.write_line(f"{cat:<20} {ok:>3}/{n:<3} {100 * ok / n:5.1f}%{note}")
    tr.write_line(f"{'overall':<20} {total_ok:>3}/{total:<3} {100 * total_ok / total:5.1f}%")
