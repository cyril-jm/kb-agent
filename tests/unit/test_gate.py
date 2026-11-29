"""门禁检查逻辑的单元测试。"""

from evals.gate import check


def base_report(**overall: float) -> dict[str, object]:
    return {
        "no_leak_violations": 0,
        "overall": {"refusal_ok": 0.95, **overall},
        "ragas": {},
    }


def test_all_pass() -> None:
    report = base_report(hit_at_5=0.9)
    results = check(report, {})
    assert all(ok for _name, ok, _detail in results)


def test_no_leak_is_hard_gate() -> None:
    report = base_report(hit_at_5=1.0)
    report["no_leak_violations"] = 1
    results = check(report, {})
    assert any(not ok for name, ok, _detail in results if "no_leak" in name)


def test_refusal_ok_floor() -> None:
    report = base_report(refusal_ok=0.5)
    results = check(report, {})
    assert any(not ok for name, ok, _detail in results if "refusal_ok" in name)


def test_hit_not_below_baseline() -> None:
    baseline = {"overall": {"hit_at_5": 0.92}}
    assert all(ok for _n, ok, _d in check(base_report(hit_at_5=0.93), baseline))
    assert any(
        not ok for name, ok, _d in check(base_report(hit_at_5=0.9), baseline) if "hit_at_5" in name
    )


def test_faithfulness_floor_and_baseline() -> None:
    report = base_report()
    report["ragas"] = {"faithfulness": 0.85}
    assert all(ok for _n, ok, _d in check(report, {}))
    low = base_report()
    low["ragas"] = {"faithfulness": 0.7}
    assert any(not ok for name, ok, _d in check(low, {}) if "faithfulness" in name)
    # 上一版更高时取两者较大值
    stronger_baseline = {"ragas": {"faithfulness": 0.9}}
    higher = base_report()
    higher["ragas"] = {"faithfulness": 0.85}
    results = check(higher, stronger_baseline)
    assert any(not ok for name, ok, _d in results if "faithfulness" in name)


def test_retrieval_p95_factor() -> None:
    report = dict(base_report())
    report["retrieval_p95_ms"] = 100.0
    baseline = {"retrieval_p95_ms": 100.0}
    assert all(ok for _n, ok, _d in check(report, baseline))
    slow = dict(base_report())
    slow["retrieval_p95_ms"] = 120.0
    assert any(not ok for name, ok, _d in check(slow, baseline) if "检索 p95" in name)
