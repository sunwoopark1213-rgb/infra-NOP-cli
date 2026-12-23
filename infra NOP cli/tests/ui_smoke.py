"""streamlit 이 없는 환경에서 app.py 를 스텁으로 실행해 파이썬 오류(이름/속성/키 오류)를 점검한다.
※ Streamlit 실제 렌더링을 검증하는 것은 아니다. 실제 화면 확인은 `python -m streamlit run app.py` 로 해야 한다."""
import contextlib, runpy, sys, tempfile, types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class Rerun(Exception):
    pass


class SS(dict):
    """실제 st.session_state 처럼 속성 접근을 지원하는 dict."""
    def __getattr__(self, k):
        try: return self[k]
        except KeyError: raise AttributeError(k)
    def __setattr__(self, k, v): self[k] = v


def make_stub(menu, press, text_vals):
    st = types.ModuleType("streamlit")
    st.session_state = SS()
    seen = {"calls": 0}

    class Ctx:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def __getattr__(self, n): return lambda *a, **k: stub_fn(n)(*a, **k)

    def stub_fn(name):
        def f(*a, **k):
            seen["calls"] += 1
            key = k.get("key")
            if name == "radio": return menu
            if name == "button": return key in press
            if name == "form_submit_button": return key in press or (a and a[0] in press)
            if name == "text_input": return text_vals.get(key, "")
            if name == "text_area": return text_vals.get(key, "")
            if name == "selectbox":
                opts = list(a[1]) if len(a) > 1 else list(k.get("options", []))
                return text_vals.get(key, opts[0] if opts else None)
            if name == "multiselect": return text_vals.get(key, [])
            if name == "checkbox": return False
            if name == "columns":
                n = a[0] if isinstance(a[0], int) else len(a[0])
                return [Ctx() for _ in range(n)]
            if name == "tabs": return [Ctx() for _ in a[0]]
            if name in ("expander", "form", "sidebar", "spinner"): return Ctx()
            if name == "rerun": raise Rerun()
            if name == "stop": raise SystemExit
            return Ctx()
        return f

    for n in ("set_page_config title markdown caption write code metric info warning error success dataframe download_button progress divider subheader text radio button form_submit_button "
              "text_input text_area selectbox multiselect checkbox columns tabs expander form spinner rerun stop").split():
        setattr(st, n, stub_fn(n))
    st.sidebar = Ctx()
    return st, seen


def run_app(menu, press=(), text_vals=None, state=None):
    st, seen = make_stub(menu, set(press), text_vals or {})
    if state:
        st.session_state.update(state)
    sys.modules["streamlit"] = st
    try:
        runpy.run_path(str(ROOT / "app.py"), run_name="__main__")
    except Rerun:
        pass
    return st, seen


if __name__ == "__main__":
    from sim import loader
    menus = ["🏠 메인 대시보드", "1. PHP2Shell 보안 대응", "2. Nutanix HCI 장애 대응", "3. NetApp ONTAP 장애 대응", "4. Lenovo XCC 하드웨어 장애 대응",
             "5. 통합 복합 장애 훈련", "6. 자유 실습 및 가상 CLI", "7. 훈련 기록 및 복습", "8. 시나리오 및 구현 현황"]
    st, seen = None, None
    # 1) 모든 메뉴, 실습 없음
    for m in menus:
        run_app(m); print("OK(idle)", m)
    # 2) 실습 시작 → 각 버튼 경로
    import sim.engine as E
    for lab in (1, 6, 13, 20, 34):
        st, _ = run_app("1. PHP2Shell 보안 대응", press={f"start_synology_{lab}"} if lab == 1 else set())
        eng = E.Engine(store=tempfile.mkdtemp()); eng.execute(f"lab start {lab}")
        for m in menus:
            run_app(m, state={"eng": eng, "idle": []}); 
        for key in ("q_approve", "q_wait", "q_verify", "q_escalate", "q_compare", "q_hint", "q_status", "act_risk", "q_finish", "q_reset2", "evi_show"):
            run_app("1. PHP2Shell 보안 대응", press={key}, state={"eng": eng, "idle": []})
        run_app("1. PHP2Shell 보안 대응", press={"cmd_pick_run"}, text_vals={"cmd_pick": sorted(eng.cmds)[0]}, state={"eng": eng, "idle": []})
        run_app("1. PHP2Shell 보안 대응", press={"결과"}, text_vals={"cmd_line": "help"}, state={"eng": eng, "idle": []})
        print("OK(active)", lab, eng.s["status"])
    # 3) 자유 실습 / 기록 / 현황
    eng = E.Engine(store=tempfile.mkdtemp())
    run_app("6. 자유 실습 및 가상 CLI", press={"free_go"}, text_vals={"free_f": ["C1"], "free_h": ["lenovo"]}, state={"eng": eng, "idle": []})
    print("OK(free)", eng.s and eng.s["lab_id"])
    run_app("7. 훈련 기록 및 복습", state={"eng": eng, "idle": []}); run_app("8. 시나리오 및 구현 현황", state={"eng": eng, "idle": []})
    print("UI smoke 완료")
