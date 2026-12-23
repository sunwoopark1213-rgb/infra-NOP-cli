"""UI(app.py)가 사용하는 데이터 가공 함수. Streamlit 에 의존하지 않아 단독 테스트가 가능하다."""
import json
import time
from pathlib import Path

from . import loader

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
STATUS_FILE = DATA / "test_status.json"

DOMAIN_MENU = [
    ("synology", "1. PHP2Shell 보안 대응"), ("nutanix", "2. Nutanix HCI 장애 대응"),
    ("ontap", "3. NetApp ONTAP 장애 대응"), ("lenovo", "4. Lenovo XCC 하드웨어 장애 대응"),
    ("integrated", "5. 통합 복합 장애 훈련"),
]
DOMAIN_CONSOLE = {"synology": "DSM 관리 화면/터미널 (가상)", "nutanix": "Prism / CVM 터미널 (가상)", "ontap": "ONTAP CLI (가상)",
                  "lenovo": "XCC 관리 화면 (가상)", "integrated": "복합 콘솔 (가상)", "free": "자유 실습 콘솔 (가상)"}

REQUIRED_FILES = [
    "data/advisories.json", "data/assets.json",
    *[f"data/baselines/{n}.json" for n in ("synology", "nutanix", "ontap", "lenovo")],
    *[f"data/cmdlib/{n}.json" for n in ("synology", "nutanix", "ontap", "lenovo")],
    *[f"data/actionlib/{n}.json" for n in ("synology", "nutanix", "ontap", "lenovo")],
    *[f"data/scenarios/{n}.json" for n in ("synology", "nutanix", "ontap", "lenovo", "integrated")],
    "sim/engine.py", "sim/loader.py", "sim/advisory.py",
]


def env_check():
    """누락된 필수 파일/폴더/쓰기 권한 문제를 한국어 메시지 리스트로 반환 (문제 없으면 빈 리스트)."""
    problems = []
    for rel in REQUIRED_FILES:
        p = BASE / rel
        if not p.exists():
            problems.append(f"필수 파일이 없습니다: {rel} → 프로젝트 폴더를 다시 압축 해제하거나 백업에서 복원하세요.")
        elif rel.endswith(".json"):
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except ValueError as e:
                problems.append(f"JSON 형식 오류: {rel} ({e}) → 파일을 수정한 경우 따옴표/쉼표를 확인하세요.")
    store = BASE / "data_store"
    try:
        store.mkdir(parents=True, exist_ok=True)
        t = store / ".write_test"
        t.write_text("ok", encoding="utf-8")
        t.unlink()
    except OSError as e:
        problems.append(f"data_store 폴더에 쓸 수 없습니다 ({e}) → 폴더 권한 또는 읽기 전용 속성을 확인하세요.")
    if not problems:
        try:
            loader.all_scenarios()
        except Exception as e:  # 시나리오 데이터 오류
            problems.append(f"시나리오 데이터를 해석하지 못했습니다: {e}")
    return problems


def load_test_status():
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def assets():
    return json.loads((DATA / "assets.json").read_text(encoding="utf-8"))


def domain_scenarios(dom):
    return [s for s in loader.all_scenarios() if s["domain"] == dom]


def lab_status_map(history, active_lab_id=None):
    done = {r["lab_id"] for r in history if r.get("completed")}
    tried = {r["lab_id"] for r in history}
    m = {}
    for s in loader.all_scenarios():
        i = s["id"]
        if i == active_lab_id:
            m[i] = "진행 중"
        elif i in done:
            m[i] = "완료"
        elif i in tried:
            m[i] = "미완료(중단/미해결)"
        else:
            m[i] = "미시작"
    return m


def dashboard_stats(history, active):
    scs = loader.all_scenarios()
    st = lab_status_map(history, active["lab_id"] if active and active["status"] == "active" else None)
    by_dom = {}
    for s in scs:
        by_dom.setdefault(s["domain"], []).append(s)
    return {
        "total": len(scs), "domains": len(by_dom),
        "active": [i for i, v in st.items() if v == "진행 중"], "done": [i for i, v in st.items() if v == "완료"],
        "unfinished": [i for i, v in st.items() if v == "미완료(중단/미해결)"],
        "minutes": sum(s["minutes"] for s in scs), "by_domain": {d: len(v) for d, v in by_dom.items()}, "status": st,
    }


def stage_text(s):
    """현재 단계 표시 문구."""
    if s is None:
        return "대기 (활성 실습 없음)"
    if s["status"] != "active":
        return "종료 (평가 확인)"
    if s.get("verified_ok"):
        return "사후 검증 통과 → lab finish 가능"
    if s["actions_log"]:
        return "조치 실행 후 재확인 / 사후 검증 단계"
    if s["collected"]:
        return "정보 수집 및 원인 분석 단계"
    return "장애 접수 → 초기 상황 확인 단계"


def command_rows(engine):
    rows = []
    for name, spec in sorted(engine.cmds.items()):
        rows.append({"명령어": name, "설명": spec.get("desc", ""), "출처 구분": "모델·버전별 확인 필요(가상 출력)" if spec.get("unverified") else "공식 명령 형식 기반(출력은 가상)",
                     "출력 읽는 법": spec.get("guide", "")})
    return rows


def action_rows(engine):
    risk = {"low": "낮음", "medium": "보통", "high": "높음", "critical": "치명적"}
    return [{"조치 ID": a["id"], "내용": a["label"], "위험도": risk.get(a.get("risk", "low"), "-"), "승인 필요": "예" if a.get("approval") else "-",
             "선행 점검": ", ".join(engine.sc["checks"].get(t, {}).get("label", t) for t in a.get("req", [])) or "-"} for a in engine.sc["actions"]]


def checklist_rows(engine):
    s, sc = engine.s, engine.sc
    return [{"완료": "✔" if t in s["collected"] else "☐", "점검 항목": c["label"], "필수": "필수" if c.get("req") else "", "분류": c.get("cat", "")} for t, c in sc["checks"].items()]


def status_table(test_status):
    """시나리오 및 구현 현황 표. 테스트를 실행하지 않았다면 '테스트 미실행'으로 표시한다."""
    rows = []
    sc_res = (test_status or {}).get("scenarios", {})
    for s in loader.all_scenarios():
        cm = loader.cmdlib(s["domains"])
        unv = sum(1 for c in cm.values() if c.get("unverified"))
        r = sc_res.get(s["id"])
        if r is None:
            test = "테스트 미실행"
        else:
            test = "통과" if r.get("solution") == "pass" and r.get("critical_blocked") and r.get("do_nothing_unresolved") else "실패"
        rows.append({"Lab": s["lab"], "ID": s["id"], "분야": loader.DOMAIN_LABEL.get(s["domain"], s["domain"]), "제목": s["title"], "난이도": s["difficulty"], "예상(분)": s["minutes"],
                     "구현": "구현됨(데이터+정답경로 존재)", "자동 테스트": test, "점수(정답 경로)": (r or {}).get("score", "-"), "검증 필요 명령 수": unv})
    return rows


def history_csv(history):
    import csv, io
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["시각", "Lab", "ID", "제목", "결과", "점수", "완료", "힌트", "가상훈련용조합", "비고"])
    for r in history:
        w.writerow([r["time"], r["lab"], r["lab_id"], r["title"], r["result"], r["score"], "Y" if r.get("completed") else "N", r.get("hints", 0),
                    "Y" if r.get("virtual_combo") else "N", "SIMULATION / 가상 데이터"])
    return buf.getvalue()


def history_markdown(history):
    L = ["# 훈련 기록 (SIMULATION / 가상 데이터)", "", "| 시각 | Lab | ID | 제목 | 결과 | 점수 |", "|---|---|---|---|---|---|"]
    L += [f"| {r['time']} | {r['lab']} | {r['lab_id']} | {r['title']} | {r['result']} | {r['score']} |" for r in history] or ["| (기록 없음) | | | | | |"]
    L += ["", "※ 시뮬레이션 점수는 실무 숙련도를 확정하지 않습니다."]
    return "\n".join(L)
