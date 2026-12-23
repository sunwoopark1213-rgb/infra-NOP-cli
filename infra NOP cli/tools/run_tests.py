"""전체 자동 테스트 실행 + data/test_status.json 기록.  사용: python tools/run_tests.py"""
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sim import loader                 # noqa: E402
from sim.engine import Engine          # noqa: E402
from tests import solutions            # noqa: E402


def per_scenario():
    res = {}
    for s in loader.all_scenarios():
        r = {}
        d = tempfile.mkdtemp()
        e = Engine(store=d)
        solutions.play(e, s)
        r["solution"] = "pass" if (e.s["verified_ok"] and e.s["resolved"] and e.s["score"] >= 85) else "fail"
        r["score"] = e.s["score"]
        e = Engine(store=d)
        e.execute(f"lab start {s['lab']}")
        e.execute("verify")
        e.execute("lab finish")
        r["do_nothing_unresolved"] = not e.s["verified_ok"]
        ok = True
        for a in s["actions"]:
            if a.get("risk") == "critical":
                e.execute(f"lab start {s['lab']}")
                e.execute("approve")
                before = json.dumps(e.s["state"], sort_keys=True)
                out = "\n".join(x["out"] for x in e.execute(f"action run {a['id']}"))
                ok = ok and ("중단" in out) and before == json.dumps(e.s["state"], sort_keys=True)
        r["critical_blocked"] = ok
        res[s["id"]] = r
        shutil.rmtree(d, ignore_errors=True)
    return res


def main():
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    scen = per_scenario()
    status = {"ran_at": time.strftime("%Y-%m-%d %H:%M:%S"),
              "unit": {"total": result.testsRun, "failures": len(result.failures), "errors": len(result.errors), "ok": result.wasSuccessful()},
              "scenarios": scen}
    (ROOT / "data" / "test_status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = [k for k, v in scen.items() if v["solution"] != "pass" or not v["critical_blocked"] or not v["do_nothing_unresolved"]]
    print(f"\n[결과] 단위 테스트 {result.testsRun}건 ({'통과' if result.wasSuccessful() else '실패'}), 시나리오 {len(scen)}개 중 실패 {len(bad)}개 {bad}")
    print("기록: data/test_status.json")
    return 0 if result.wasSuccessful() and not bad else 1


if __name__ == "__main__":
    sys.exit(main())
