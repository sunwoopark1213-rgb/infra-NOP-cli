"""시나리오별 정답 경로(자동 재생용). 명령 목록은 시나리오의 checks/cmdlib 에서 자동 생성한다."""
from sim import loader

# 조치 순서 (wait = 시간 경과, escalate = 에스컬레이션)
FIX = {
    "A1": ["update_php", "update_calendar"], "A2": ["restrict_external", "update_php"],
    "A3": ["confirm_calendar_version", "migrate_php_profile"], "A4": ["fix_profile"],
    "A5": ["preserve_evidence", "isolate_nas", "notify_security"],
    "B1": ["power_fix", "wait"], "B2": ["restart_cvm_svc"], "B3": ["replace_disk", "wait", "wait"],
    "B4": ["fix_switch_vlan", "wait"], "B5": ["collect_logs", "escalate"],
    "B6": ["wait", "wait", "enter_maint", "do_hw_work", "exit_maint"],
    "B7": ["check_matrix", "fix_n_vlan", "reseat_disk", "apply_license", "wait"],
    "C1": ["replace_disk", "wait", "wait"], "C2": ["assign_disk"], "C3": ["collect_support", "hold_change", "escalate"],
    "C4": ["escalate", "replace_disk_5", "replace_disk_6", "wait", "wait"], "C5": ["fix_ha_link"],
    "C6": ["fix_lif"], "C7": ["fix_net_path"],
    "D1": ["replace_psu"], "D2": ["replace_fan", "wait"], "D3": ["replace_dimm"], "D4": ["replace_drive", "wait", "wait"],
    "D5": ["replace_cable"], "D6": ["collect_service_data", "escalate"], "D7": ["hold_work", "clear_airflow", "wait"],
    "D8": ["check_compat", "apply_prereq_fw", "retry_fw"], "D9": ["reset_xcc_ip"], "D10": ["fix_pdu", "ack_events"],
    "E1": ["fix_switch_port", "fix_switch_vlan", "wait"], "E2": ["escalate", "fix_ha_link", "replace_disk", "wait", "wait"],
    "E3": ["replace_psu", "wait"], "E4": ["fix_profile", "fix_calendar_service"], "E5": ["reconcile", "collect_logs", "escalate"],
}
PING = {"B1": "192.0.2.12", "B4": "192.0.2.15", "E1": "192.0.2.15", "E5": "192.0.2.17", "D9": "192.0.2.81"}


def tag_commands(sc):
    """checks 의 태그 → 실행 명령 목록."""
    cmds = loader.cmdlib(sc["domains"])
    for c in sc.get("commands", []):
        cmds[c["cmd"].lower()] = c
    by_tag = {}
    for name, spec in cmds.items():
        tg = spec.get("tag")
        for t in ([tg] if isinstance(tg, str) else (tg or [])):
            by_tag.setdefault(t, name)
    out = []
    for t in sc["checks"]:
        if t == "ping":
            out.append(f"ping {PING[sc['id']]}")
        elif t == "advisory":
            out.append("advisory compare")
        else:
            out.append(by_tag[t])
    return out


def build_steps(sc):
    sid = sc["id"]
    cmds = tag_commands(sc)
    steps = [f"lab start {sc['lab']}"] + cmds
    correct = [c["id"] for c in sc.get("causes", []) if c.get("correct")]
    if correct:
        steps.append("diagnose " + " ".join(correct))
    steps.append("approve")
    for a in FIX[sid]:
        if a in ("wait", "escalate"):
            steps.append(a)
        else:
            steps += [f"risk {a}", f"action run {a}"]
    steps += cmds
    steps += ["compare", "note 정답 경로 재생 (자동 테스트)", "verify", "lab finish"]
    return steps


def play(engine, sc):
    outs = []
    for s in build_steps(sc):
        for e in engine.execute(s):
            outs.append((s, e["out"], e["ok"]))
    return outs
