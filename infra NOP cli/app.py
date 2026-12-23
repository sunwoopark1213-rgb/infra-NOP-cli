"""인프라 엔지니어 현장 작업 및 장애 대응 시뮬레이터 (Streamlit UI).

실행:  python -m streamlit run app.py
- 모든 장비/IP/시리얼/출력은 가상 데이터입니다. 실제 장비에 연결하지 않으며 OS 명령/SSH 를 실행하지 않습니다.
"""
import sys
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sim import loader, ui_data                    # noqa: E402
from sim.engine import Engine, RISK_KO, SIM_BANNER  # noqa: E402

st.set_page_config(page_title="인프라 현장 작업 시뮬레이터", page_icon="🛠️", layout="wide")

MENUS = ["🏠 메인 대시보드"] + [m for _, m in ui_data.DOMAIN_MENU] + ["6. 자유 실습 및 가상 CLI", "7. 훈련 기록 및 복습", "8. 시나리오 및 구현 현황"]
DOM_BY_MENU = {m: d for d, m in ui_data.DOMAIN_MENU}

# ------------------------------------------------------------------ 환경 점검
problems = ui_data.env_check()
if problems:
    st.error("프로그램을 시작할 수 없습니다. 아래 문제를 해결한 뒤 새로고침(F5)하세요.")
    for p in problems:
        st.markdown(f"- {p}")
    st.stop()

# ------------------------------------------------------------------ 세션
if "eng" not in st.session_state:
    eng0 = Engine()
    eng0.load()
    st.session_state.eng = eng0
    st.session_state.idle = []
eng: Engine = st.session_state.eng


def run(line):
    """가상 CLI 한 줄을 실행. 활성 실습이 없을 때의 출력은 idle 에 보관."""
    res = eng.execute(line)
    if eng.s is None:
        st.session_state.idle = res
    else:
        st.session_state.idle = []
    st.rerun()


def start_lab(n):
    run(f"lab start {n}")


# ------------------------------------------------------------------ 공통 UI 조각
def sim_banner():
    st.warning(f"🔶 {SIM_BANNER}  모든 장비·IP·시리얼·출력은 가상이며, 실제 작업 전에는 공식 문서와 작업 승인 절차를 반드시 확인하세요.")


def render_workspace():
    s, sc = eng.s, eng.sc
    if s is None:
        st.info("활성 실습이 없습니다. 아래 목록에서 실습을 시작하거나, 콘솔에 `lab list` → `lab start 1` 을 입력하세요.")
        for e in st.session_state.get("idle", []):
            st.code(f"{e['prompt']} {e['cmd']}\n{e['out']}", language="text")
        with st.form("idle_form", clear_on_submit=True):
            line = st.text_input("가상 명령 입력 (예: lab list, lab start 1)", key="idle_line")
            if st.form_submit_button("실행") and line.strip():
                run(line)
        return

    # 상단: 현장/장비/단계/난이도
    st.markdown(f"### Lab {s['lab']} · [{s['lab_id']}] {s['title']}")
    c1, c2, c3, c4 = st.columns([2, 3, 3, 1])
    c1.metric("가상 현장", sc["site"].replace("가상 현장: ", ""))
    c2.metric("장비 번호", ", ".join(d.split(" ")[0] for d in sc["devices"]) or "-")
    c3.metric("현재 단계", ui_data.stage_text(s))
    c4.metric("난이도", sc["difficulty"])
    if sc.get("virtual_combo"):
        st.info("※ 가상 훈련용 조합입니다. 실제 제품에서 이 조합이 발생 가능한지 검증되지 않았습니다.")

    with st.expander("📋 장애 접수 / 현장 상황", expanded=s["n_cmds"] <= 1):
        st.write(sc["briefing"])
        st.caption("콘솔 입력창에 `help` 를 입력하면 전체 명령 도움말을 볼 수 있습니다.")

    finished = s["status"] != "active"
    tab_console, tab_cmds, tab_actions, tab_check, tab_evi = st.tabs(
        ["💻 콘솔 / 결과", "📖 지원 명령어", "🛠 조치 목록", "✅ 점검 체크리스트", "🗂 증적 / 전후 비교"])

    with tab_console:
        st.caption(f"콘솔: {ui_data.DOMAIN_CONSOLE.get(sc['domain'], '가상 콘솔')}  ·  프롬프트 {eng.prompt()}")
        for e in s["transcript"][-25:]:
            head = f"{e['prompt']} {e['cmd']}\n" if e.get("cmd") else ""
            st.code(head + (e["out"] or ""), language="text")
            if e.get("guide"):
                st.caption("🔎 출력 읽는 법: " + e["guide"])
        if not finished:
            with st.form("cmd_form", clear_on_submit=True):
                line = st.text_input("가상 명령 입력 (예: cluster status · action run <ID> · verify · lab finish)", key="cmd_line")
                if st.form_submit_button("명령 실행") and line.strip():
                    run(line)
            names = sorted(eng.cmds)
            q1, q2 = st.columns([5, 1])
            pick = q1.selectbox("사용 가능한 명령에서 선택", ["(선택)"] + names, key="cmd_pick")
            if q2.button("실행", key="cmd_pick_run") and pick != "(선택)":
                run(pick)
            b = st.columns(7)
            for col, (label, cmd) in zip(b, [("승인 확인", "approve"), ("시간 경과", "wait"), ("사후 검증", "verify"), ("에스컬레이션", "escalate"),
                                              ("전후 비교", "compare"), ("힌트(-2)", "hint"), ("상태", "status")]):
                if col.button(label, key=f"q_{cmd}"):
                    run(cmd)
            d = st.columns(4)
            if d[0].button("📊 실습 종료·평가", key="q_finish"):
                run("lab finish")
            if d[1].button("⏹ 작업 중단", key="q_stop"):
                run("lab stop")
            if d[2].button("🔁 같은 실습 다시", key="q_reset"):
                run("lab reset")
            if d[3].button("💡 해설 보기(-10)", key="q_explain"):
                run("explain")
        else:
            st.success(f"실습이 종료되었습니다: {s['result']} · {s['score']}점 (가상 훈련 점수)")
            if st.button("🔁 같은 실습 다시", key="q_reset2"):
                run("lab reset")

    with tab_cmds:
        st.caption("이 시나리오에서 사용할 수 있는 가상 명령입니다. 지원되지 않는 명령은 정상 실행된 것처럼 표시하지 않습니다.")
        st.dataframe(ui_data.command_rows(eng), use_container_width=True, hide_index=True)
        st.caption("공통 명령: lab list/start/status/reset/stop/finish, help, commands, hint, note, evidence, compare, diagnose, action list/run, risk, approve, wait, verify, escalate, explain, ping <가상IP>")

    with tab_actions:
        st.caption("조치 전에는 위험 검토(risk) → 승인(approve) → 실행 순서를 지키세요. 정답 여부는 표시하지 않습니다.")
        st.dataframe(ui_data.action_rows(eng), use_container_width=True, hide_index=True)
        if not finished:
            ids = [a["id"] for a in sc["actions"]]
            labels = {a["id"]: f"{a['id']} · {a['label']} (위험 {RISK_KO.get(a.get('risk', 'low'))}{', 승인 필요' if a.get('approval') else ''})" for a in sc["actions"]}
            sel = st.selectbox("조치 선택", ids, format_func=lambda i: labels[i], key="act_sel")
            a1, a2 = st.columns(2)
            if a1.button("⚠ 위험 검토 (risk)", key="act_risk"):
                run(f"risk {sel}")
            if a2.button("▶ 조치 실행", key="act_run"):
                run(f"action run {sel}")
            causes = [c for c in sc.get("causes", [])]
            if causes:
                chosen = st.multiselect("판단한 원인 (diagnose)", [c["id"] for c in causes], format_func=lambda i: next(c["label"] for c in causes if c["id"] == i), key="diag_sel")
                if st.button("원인 제출", key="diag_go") and chosen:
                    run("diagnose " + " ".join(chosen))

    with tab_check:
        st.dataframe(ui_data.checklist_rows(eng), use_container_width=True, hide_index=True)
        req = [c for c in sc["checks"].values() if c.get("req")]
        done = sum(1 for t, c in sc["checks"].items() if c.get("req") and t in s["collected"])
        st.progress(done / len(req) if req else 1.0, text=f"필수 점검 {done}/{len(req)}")
        st.caption("점검 항목을 많이 선택했다고 점수가 오르지 않습니다. 필수 선행 점검 누락, 위험한 조치, 사후 검증 미실행은 감점됩니다.")

    with tab_evi:
        with st.form("note_form", clear_on_submit=True):
            note = st.text_input("작업 메모 / 판단 근거 기록 (증적)", key="note_line")
            if st.form_submit_button("메모 저장") and note.strip():
                run(f"note {note}")
        if st.button("현재 증적 보기", key="evi_show"):
            run("evidence")
        st.download_button("⬇ 작업 증적 Markdown", eng.export_markdown(), file_name=f"evidence_{s['lab_id']}.md", mime="text/markdown")
        st.download_button("⬇ 작업 증적 CSV", eng.export_csv(), file_name=f"evidence_{s['lab_id']}.csv", mime="text/csv")
        st.caption("모든 내보내기 파일에는 SIMULATION / 가상 데이터 표시가 포함됩니다.")


def render_scenario_list(dom):
    hist = eng.history()
    stat = ui_data.lab_status_map(hist, eng.s["lab_id"] if eng.s and eng.s["status"] == "active" else None)
    st.markdown("#### 실습 목록")
    st.caption("`lab start <번호>` 로 시작하면 이전 실습의 상태·화면·증적이 모두 초기화됩니다. (진행하던 내용은 '중단'으로 훈련 기록에 보관)")
    for sc in ui_data.domain_scenarios(dom):
        with st.expander(f"Lab {sc['lab']} · [{sc['id']}] {sc['title']}  —  {sc['difficulty']} · {sc['minutes']}분 · {stat[sc['id']]}"):
            st.write(sc["briefing"])
            st.caption("장비: " + ", ".join(sc["devices"]))
            if st.button(f"▶ Lab {sc['lab']} 시작", key=f"start_{dom}_{sc['lab']}"):
                start_lab(sc["lab"])


# ------------------------------------------------------------------ 사이드바
with st.sidebar:
    st.title("🛠️ 현장 작업 시뮬레이터")
    st.caption(SIM_BANNER)
    menu = st.radio("메뉴", MENUS, key="menu")
    st.divider()
    if eng.s:
        st.markdown(f"**현재 실습**: Lab {eng.s['lab']} [{eng.s['lab_id']}]  \n상태: {eng.s['status']}  \n단계: {ui_data.stage_text(eng.s)}")
    else:
        st.markdown("**현재 실습**: 없음")
    st.caption("빠른 시작: 콘솔에서 `lab list` → `lab start 1`")

sim_banner()

# ------------------------------------------------------------------ 페이지
if menu == MENUS[0]:
    st.title("인프라 현장 작업 및 장애 대응 시뮬레이터")
    hist = eng.history()
    stats = ui_data.dashboard_stats(hist, eng.s)
    m = st.columns(5)
    m[0].metric("전체 훈련 분야", f"{stats['domains']}개 (4개 장비 + 복합)")
    m[1].metric("전체 시나리오", stats["total"])
    m[2].metric("진행 중", len(stats["active"]))
    m[3].metric("완료", len(stats["done"]))
    m[4].metric("미완료(중단/미해결)", len(stats["unfinished"]))
    st.caption(f"전체 예상 훈련 시간 합계: 약 {stats['minutes']}분 · 분야별 시나리오 수: " + ", ".join(f"{loader.DOMAIN_LABEL.get(d, d)} {n}" for d, n in stats["by_domain"].items()))
    ts = ui_data.load_test_status()
    if ts:
        u = ts["unit"]
        st.success(f"자동 테스트 최근 실행 {ts['ran_at']} · 단위 테스트 {u['total']}건 ({'통과' if u['ok'] else '실패 있음'}) · 시나리오 {len(ts['scenarios'])}개 정답 경로 검증")
    else:
        st.info("자동 테스트가 아직 실행되지 않았습니다. `python tools/run_tests.py` 를 실행하세요. (미실행 상태는 '테스트 완료'로 표시하지 않습니다)")
    st.markdown("#### 시나리오별 난이도 / 예상 시간 / 상태")
    st.dataframe([{"Lab": s["lab"], "ID": s["id"], "분야": loader.DOMAIN_LABEL.get(s["domain"], s["domain"]), "제목": s["title"], "난이도": s["difficulty"], "예상(분)": s["minutes"],
                   "상태": stats["status"][s["id"]]} for s in loader.all_scenarios()], use_container_width=True, hide_index=True)
    st.markdown("#### 최근 훈련 결과")
    if hist:
        st.dataframe([{"시각": r["time"], "Lab": r["lab"], "ID": r["lab_id"], "제목": r["title"], "결과": r["result"], "점수": r["score"]} for r in hist[-8:][::-1]], use_container_width=True, hide_index=True)
    else:
        st.caption("아직 훈련 기록이 없습니다.")
    with st.expander("가상 자산 목록 (시리얼/IP 모두 가상, 문서화용 예약 대역 사용)"):
        st.dataframe(ui_data.assets(), use_container_width=True, hide_index=True)
    st.markdown("#### 작업 영역")
    render_workspace()

elif menu in DOM_BY_MENU:
    dom = DOM_BY_MENU[menu]
    st.title(menu)
    render_workspace()
    st.divider()
    render_scenario_list(dom)

elif menu.startswith("6."):
    st.title(menu)
    st.caption("자유 실습: 정상/장애 상태와 심각도, 가상 IP/버전 값을 조합합니다. 지원되지 않는 명령은 실행되지 않으며 실제 시스템에는 접근하지 않습니다.")
    with st.expander("➕ 새 가상 장애 구성", expanded=eng.s is None):
        healthy = st.multiselect("정상 상태로 포함할 장비 분야", ["synology", "nutanix", "ontap", "lenovo"], format_func=lambda d: loader.DOMAIN_LABEL.get(d, d), key="free_h")
        opts = [s["id"] for s in loader.all_scenarios()]
        title = {s["id"]: f"{s['id']} · {s['title']}" for s in loader.all_scenarios()}
        faults = st.multiselect("적용할 장애 (여러 개 조합 가능)", opts, format_func=lambda i: title[i], key="free_f")
        sev = st.selectbox("장애 심각도", ["low", "mid", "high"], index=1, format_func=lambda v: {"low": "낮음 (INFO)", "mid": "보통 (WARNING)", "high": "높음 (CRITICAL)"}[v], key="free_sev")
        sets = st.text_area("가상 값 설정 (한 줄에 하나, 형식: 경로=값  예: xcc.ip=192.0.2.99 , sys.mem_total=128)", key="free_set")
        if st.button("▶ 자유 실습 시작", key="free_go"):
            toks = ",".join([f"healthy:{h}" for h in healthy] + faults)
            kv = [ln.strip() for ln in sets.splitlines() if "=" in ln and " " not in ln.strip()]
            if not toks:
                st.error("정상 분야 또는 장애를 하나 이상 선택하세요.")
            else:
                run(f"lab free {toks} sev={sev}" + (" set " + " ".join(kv) if kv else ""))
    render_workspace()
    st.caption("예시: `lab free C1,D1 sev=high` · `lab free healthy:ontap,D2 set sys.mem_total=128` · `lab reset`(같은 상황 다시 실행)")

elif menu.startswith("7."):
    st.title(menu)
    hist = eng.history()
    if not hist:
        st.info("훈련 기록이 없습니다.")
    else:
        st.dataframe([{"시각": r["time"], "Lab": r["lab"], "ID": r["lab_id"], "제목": r["title"], "결과": r["result"], "점수": r["score"], "힌트": r.get("hints", 0),
                       "가상훈련용 조합": "Y" if r.get("virtual_combo") else ""} for r in hist[::-1]], use_container_width=True, hide_index=True)
        x1, x2 = st.columns(2)
        x1.download_button("⬇ 훈련 기록 CSV", ui_data.history_csv(hist), file_name="training_history.csv", mime="text/csv")
        x2.download_button("⬇ 훈련 기록 Markdown", ui_data.history_markdown(hist), file_name="training_history.md", mime="text/markdown")
        pick = st.selectbox("상세 보기", range(len(hist)), format_func=lambda i: f"{hist[i]['time']} · {hist[i]['lab_id']} · {hist[i]['result']} ({hist[i]['score']}점)", key="hist_pick")
        for it in hist[pick].get("items", []):
            st.write(f"- {it['name']}: {it['got']}/{it['max']} — {it['note']}")
        if hist[pick].get("notes"):
            st.write("작업 메모: " + " / ".join(hist[pick]["notes"]))
    st.markdown("#### 복습: 시나리오 해설")
    st.caption("복습 메뉴에서 해설을 보는 것은 감점되지 않습니다. 진행 중인 실습에서 `explain` 을 쓰면 -10점입니다.")
    rev = st.selectbox("복습할 시나리오", [s["lab"] for s in loader.all_scenarios()], format_func=lambda n: f"Lab {n} · {loader.find_scenario(n)['title']}", key="rev_pick")
    rs = loader.find_scenario(rev)
    st.write(rs["explain"])
    st.markdown("**권장 진행 순서**")
    for i, w in enumerate(rs.get("walkthrough", []), 1):
        st.write(f"{i}. {w}")
    st.markdown("**실제 현장에서 별도로 확인할 내용**: 공식 제조사 문서의 모델·버전별 절차/명령 옵션, 변경 승인·작업 창·롤백 계획, 백업/스냅샷.")
    with st.expander("훈련 기록 삭제"):
        if st.checkbox("정말 삭제합니다 (되돌릴 수 없음)", key="hist_del_ok") and st.button("훈련 기록 삭제", key="hist_del"):
            eng.clear_history()
            st.rerun()

else:
    st.title(menu)
    ts = ui_data.load_test_status()
    rows = ui_data.status_table(ts)
    st.dataframe(rows, use_container_width=True, hide_index=True)
    ok = sum(1 for r in rows if r["자동 테스트"] == "통과")
    st.markdown(f"**구현 현황**: 전체 {len(rows)}개 시나리오 · 자동 테스트 통과 {ok}개 · 미실행 {sum(1 for r in rows if r['자동 테스트'] == '테스트 미실행')}개 · 실패 {sum(1 for r in rows if r['자동 테스트'] == '실패')}개")
    if not ts:
        st.warning("자동 테스트를 실행하지 않았습니다: `python tools/run_tests.py`")
    st.markdown("#### 검증되지 않은 명령어 및 절차 / 제한사항")
    st.markdown(
        "- `[모델·버전별 확인 필요]` 표시가 있는 명령은 이 프로그램이 만든 가상 훈련용 명령/출력이며 실제 제품의 명령·옵션·출력과 다를 수 있습니다.\n"
        "- `cluster status`, `genesis status`, ONTAP `storage ...`/`event log show` 계열은 실제 제품에 존재하는 명령 형식을 따르지만 **출력은 가상**이며 버전/플랫폼별로 다릅니다.\n"
        "- 노드 연쇄 효과(예: 전원 복구 → CVM 재합류)는 **가상 훈련용 규칙**입니다. 실제 제품 동작을 검증한 것이 아닙니다.\n"
        "- 혼합 노드(HX3321 + HX650 V3 CN) 지원 여부, 모델별 FRU/펌웨어 호환성, 교체 절차는 확정하지 않으며 공식 문서 확인 대상입니다.\n"
        "- Synology 수정 기준은 공식 권고문(Synology-SA-26:14)을 옮긴 것이며 마지막 확인일은 2026-10-27 입니다. 적용 전 원문 재확인이 필요합니다.\n"
        "- 시뮬레이션 점수는 실무 숙련도를 확정하지 않습니다.")
