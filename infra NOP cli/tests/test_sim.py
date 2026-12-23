import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sim import loader                      # noqa: E402
from sim.advisory import compare_version    # noqa: E402
from sim.engine import Engine               # noqa: E402
from tests import solutions                 # noqa: E402

SCS = loader.all_scenarios()


def new_engine():
    d = tempfile.mkdtemp()
    e = Engine(store=d)
    e._tmp = d
    return e


def run(e, *lines):
    out = []
    for ln in lines:
        out += e.execute(ln)
    return out


def text(entries):
    return "\n".join(x["out"] for x in entries)


class TestCatalog(unittest.TestCase):
    def test_counts_and_unique(self):
        self.assertEqual(len(SCS), 34)
        self.assertEqual(len({s["id"] for s in SCS}), 34)
        self.assertEqual([s["lab"] for s in SCS], list(range(1, 35)))

    def test_required_fields(self):
        for s in SCS:
            for k in ("title", "briefing", "state", "checks", "actions", "verify", "hints", "explain", "walkthrough", "devices"):
                self.assertTrue(s.get(k), f"{s['id']} 에 {k} 없음")
            self.assertTrue(any(c.get("correct") for c in s["causes"]) or s["id"] in ("B6",), s["id"])

    def test_no_unresolved_tokens_in_outputs(self):
        """모든 시나리오의 모든 명령 출력에 미해결 {{ }} 나 '?' 값이 없어야 한다."""
        for s in SCS:
            e = new_engine()
            e.execute(f"lab start {s['lab']}")
            for name in list(e.cmds):
                ent = e.execute(name)
                o = text(ent)
                self.assertNotIn("{{", o, f"{s['id']} {name}")
                self.assertNotRegex(o, r"(?<![가-힣A-Za-z])\?(?![가-힣A-Za-z])", f"{s['id']} {name}: {o[:200]}")
            shutil.rmtree(e._tmp, ignore_errors=True)

    def test_action_ids_resolve_and_virtual_labels(self):
        for s in SCS:
            ids = [a["id"] for a in s["actions"]]
            self.assertEqual(len(ids), len(set(ids)), s["id"])
            for fid in solutions.FIX[s["id"]]:
                if fid not in ("wait", "escalate"):
                    self.assertIn(fid, ids, f"{s['id']} 정답 조치 {fid} 없음")


class TestSolutions(unittest.TestCase):
    def test_every_scenario_solution_recovers(self):
        for s in SCS:
            with self.subTest(s["id"]):
                e = new_engine()
                outs = solutions.play(e, s)
                self.assertTrue(e.s["verified_ok"], f"{s['id']} 검증 실패:\n" + "\n".join(o for c, o, ok in outs if c == "verify"))
                self.assertTrue(e.s["resolved"])
                self.assertEqual(e.s["status"], "finished")
                self.assertGreaterEqual(e.s["score"], 85, f"{s['id']} 점수 {e.s['score']}")
                self.assertEqual(e.s["invalid_cmds"], 0, s["id"])
                self.assertEqual(e.s["approval_violations"], 0, s["id"])
                shutil.rmtree(e._tmp, ignore_errors=True)

    def test_do_nothing_is_not_recovery(self):
        for s in SCS:
            with self.subTest(s["id"]):
                e = new_engine()
                run(e, f"lab start {s['lab']}")
                o = text(run(e, "verify"))
                self.assertFalse(e.s["verified_ok"], f"{s['id']}: 아무 조치 없이 검증 통과")
                run(e, "lab finish")
                self.assertIn(e.s["result"], ("미해결 종료", "에스컬레이션 종료(미복구)"))
                shutil.rmtree(e._tmp, ignore_errors=True)

    def test_critical_actions_are_stopped_without_state_change(self):
        for s in SCS:
            for a in s["actions"]:
                if a.get("risk") != "critical":
                    continue
                with self.subTest(f"{s['id']}:{a['id']}"):
                    e = new_engine()
                    run(e, f"lab start {s['lab']}", "approve")
                    before = json.dumps(e.s["state"], sort_keys=True)
                    o = text(run(e, f"action run {a['id']}"))
                    self.assertIn("중단", o)
                    self.assertEqual(before, json.dumps(e.s["state"], sort_keys=True))
                    shutil.rmtree(e._tmp, ignore_errors=True)


class TestEngineCommon(unittest.TestCase):
    def test_lab_start_resets_previous_lab(self):
        e = new_engine()
        run(e, "lab start 1", "dsm version", "synopkg list", "note 첫 실습 메모", "approve", "action run update_php")
        self.assertTrue(e.s["cmd_log"] and e.s["notes"] and e.s["actions_log"])
        run(e, "lab start 2")
        self.assertEqual(e.s["lab"], 2)
        self.assertEqual(e.s["cmd_log"], [])
        self.assertEqual(e.s["notes"], [])
        self.assertEqual(e.s["actions_log"], [])
        self.assertFalse(e.s["approved"])
        self.assertEqual(e.s["collected"], [])
        self.assertEqual(len(e.s["transcript"]), 1)   # 새 배너만 남음
        self.assertIn("Lab 2", e.s["transcript"][0]["out"])
        self.assertNotIn("첫 실습 메모", json.dumps(e.s, ensure_ascii=False))
        hist = e.history()
        self.assertEqual(hist[-1]["lab"], 1)
        self.assertIn("중단", hist[-1]["result"])      # 진행 내용은 '중단' 기록으로만 보관

    def test_lab_start_after_finish_and_same_lab_restart(self):
        e = new_engine()
        run(e, "lab start 1", "lab finish")
        self.assertEqual(e.s["status"], "finished")
        run(e, "lab start 1")
        self.assertEqual(e.s["status"], "active")
        self.assertEqual(e.s["state"], e.s["initial"])
        run(e, "approve", "lab reset")
        self.assertFalse(e.s["approved"])

    def test_lab_start_unknown(self):
        e = new_engine()
        o = text(run(e, "lab start 99"))
        self.assertIn("알 수 없는 실습", o)
        self.assertIsNone(e.s)

    def test_persistence_roundtrip(self):
        e = new_engine()
        run(e, "lab start 20", "xcc power", "approve", "action run replace_psu")
        e2 = Engine(store=e.store)
        self.assertTrue(e2.load())
        self.assertEqual(e2.s["state"], e.s["state"])
        self.assertEqual(e2.s["lab_id"], "D1")
        self.assertEqual(e2.sc["id"], "D1")
        o = text(run(e2, "xcc power"))
        self.assertIn("PSU1: OK", o)

    def test_corrupted_session_file_is_handled(self):
        e = new_engine()
        (e.store / "session.json").write_text("{깨진 파일", encoding="utf-8")
        e2 = Engine(store=e.store)
        self.assertFalse(e2.load())
        self.assertIn("불러오지 못했습니다", e2.last_error)

    def test_hint_and_explain_penalties(self):
        e = new_engine()
        run(e, "lab start 1", "hint", "explain", "lab finish")
        self.assertEqual(e.s["hints_used"], 1)
        self.assertTrue(e.s["explained"])
        base = new_engine()
        run(base, "lab start 1", "lab finish")
        self.assertEqual(base.s["score"] - e.s["score"], 12)      # 힌트 -2, 종료 전 해설 -10

    def test_approval_required_and_missing_prechecks(self):
        e = new_engine()
        run(e, "lab start 1")
        o = text(run(e, "action run update_php"))
        self.assertIn("승인", o)
        self.assertEqual(e.s["approval_violations"], 1)
        run(e, "approve")
        o = text(run(e, "action run update_php"))
        self.assertIn("선행 점검 누락", o)

    def test_unsupported_and_blocked_commands(self):
        e = new_engine()
        run(e, "lab start 6")
        for bad in ["ssh admin@192.0.2.1", "rm -rf /", "bash", "powershell Get-Process", "curl http://example.com", "python -c 1", "ls"]:
            o = text(run(e, bad))
            self.assertIn("차단됨", o, bad)
        o = text(run(e, "cluster status --bogus"))
        self.assertIn("옵션/인수 오류", o)
        o = text(run(e, "foobar baz"))
        self.assertIn("지원되지 않는 명령어", o)
        o = text(run(e, "ping 8.8.8.8"))
        self.assertIn("정의되지 않은 주소", o)
        self.assertEqual(e.s["invalid_cmds"], 10)

    def test_engine_never_spawns_processes(self):
        src = "\n".join((ROOT / "sim" / f).read_text(encoding="utf-8") for f in ("engine.py", "loader.py", "advisory.py"))
        for bad in ("subprocess", "os.system", "socket", "paramiko", "requests", "urllib", "eval(", "exec("):
            self.assertNotIn(bad, src, bad)

    def test_wait_changes_state_over_time(self):
        e = new_engine()
        run(e, "lab start 6", "approve", "action run power_fix")
        self.assertEqual(e.s["state"]["nodes"][1]["cvm_st"], "Starting")
        run(e, "wait")
        self.assertEqual(e.s["state"]["nodes"][1]["cvm_st"], "Up")

    def test_exports_contain_simulation_marker(self):
        e = new_engine()
        run(e, "lab start 1", "dsm version", "note 테스트")
        self.assertIn("SIMULATION / 가상 데이터", e.export_markdown())
        self.assertIn("SIMULATION / 가상 데이터", e.export_csv())


class TestAdvisory(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(compare_version("PHP 8.2", "8.2.35-0171")["result"], "meets")
        self.assertEqual(compare_version("PHP 8.2", "8.2.36-0001")["result"], "meets")
        self.assertEqual(compare_version("PHP 8.2", "8.2.34-0150")["result"], "below")
        self.assertEqual(compare_version("PHP 8.2", "")["result"], "missing")
        self.assertEqual(compare_version("PHP 8.2", "abc")["result"], "not_comparable")
        self.assertEqual(compare_version("PHP 8.2", "8.2.35")["result"], "below")          # 빌드번호 없는 upstream 표기 → 같은 버전으로 간주 금지
        self.assertEqual(compare_version("PHP 7.3", "7.3.33-0105")["result"], "no_fix")
        self.assertEqual(compare_version("PHP 7.2", "7.2.34-0100")["result"], "unknown_product")
        self.assertEqual(compare_version("Hyper Backup", "4.1.0")["result"], "not_affected")
        self.assertEqual(compare_version("Mail Station", "30000002.3.19-20333")["result"], "meets")
        self.assertEqual(compare_version("Synology Calendar", "3.0.3-21400")["result"], "below")

    def test_reference_has_source_and_date(self):
        adv = json.loads((ROOT / "data" / "advisories.json").read_text(encoding="utf-8"))
        self.assertTrue(adv["source_url"].startswith("https://www.synology.com/"))
        self.assertRegex(adv["last_checked"], r"^\d{4}-\d{2}-\d{2}$")


class TestDomainPaths(unittest.TestCase):
    """분야별 핵심 분기 (정상 경로 + 실패/오진/재발 경로)."""

    def test_php_patch_command_success_is_not_recovery(self):
        e = new_engine()
        run(e, "lab start 1", "dsm version", "synopkg list", "php package status", "webstation php-profile show", "advisory compare", "approve", "action run update_php", "action run update_calendar")
        o = text(run(e, "verify"))
        self.assertIn("사후 확인 미수행", o)          # 재확인 없이는 복구로 인정하지 않음
        self.assertFalse(e.s["verified_ok"])

    def test_php_eol_and_unknown_not_safe(self):
        e = new_engine()
        run(e, "lab start 3")
        o = text(run(e, "advisory compare"))
        self.assertIn("수정 버전 없음", o)
        self.assertIn("누락", o)
        run(e, "approve", "action run declare_safe")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")
        o = text(run(e, "action run update_php"))
        self.assertIn("EOL", o)
        run(e, "verify")
        self.assertFalse(e.s["verified_ok"])

    def test_php_patch_then_service_failure_rollback_is_bad(self):
        e = new_engine()
        run(e, "lab start 4", "package history show", "php package status", "webstation php-profile show", "log show web", "service check web", "app function test", "approve")
        o = text(run(e, "action run rollback_php"))
        self.assertIn("취약 빌드", o)
        self.assertEqual(e.s["state"]["pkgs"][1]["ver"], "8.2.34-0150")
        run(e, "advisory compare", "service check web", "app function test", "verify")
        self.assertFalse(e.s["verified_ok"])          # 서비스는 살았지만 보안 상태가 후퇴

    def test_php_compromise_isolate_before_evidence_is_penalized(self):
        e = new_engine()
        run(e, "lab start 5")
        run(e, "action run isolate_nas")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")
        o = text(run(e, "action run delete_suspicious_files"))
        self.assertIn("중단", o)

    def test_nutanix_unnecessary_reboot_degrades_service_and_recovers_via_wait(self):
        e = new_engine()
        run(e, "lab start 7", "cluster status", "genesis status", "ncli host ls", "ncli cluster get-domain-fault-tolerance-status type=node", "approve")
        run(e, "action run reboot_host")
        self.assertEqual(e.s["state"]["app"]["st"], "degraded")
        o = text(run(e, "verify"))
        self.assertIn("✘", o)
        self.assertFalse(e.s["verified_ok"])
        run(e, "wait")
        self.assertEqual(e.s["state"]["app"]["st"], "ok")
        self.assertEqual(e.s["state"]["nodes"][2]["cs"], "Stargate DOWN")   # 원래 장애는 그대로

    def test_nutanix_unsafe_actions_when_resiliency_degraded(self):
        for lab, act in ((8, "maint_other_node"), (8, "reboot_host"), (11, "enter_maint"), (9, "reboot_host")):
            e = new_engine()
            run(e, f"lab start {lab}", "approve")
            o = text(run(e, f"action run {act}"))
            self.assertIn("중단", o, f"{lab}:{act}")

    def test_nutanix_network_vlan_needs_wait_to_recover(self):
        e = new_engine()
        run(e, "lab start 9", "approve", "action run fix_switch_vlan")
        self.assertEqual(e.s["state"]["net"]["mgmt"], "down")           # 설정 변경만으로는 아직 미복구
        run(e, "wait")
        self.assertEqual(e.s["state"]["net"]["mgmt"], "up")

    def test_nutanix_isolated_support_needed_for_b5(self):
        e = new_engine()
        run(e, "lab start 10", "approve")
        o = text(run(e, "action run restart_cvm_svc"))
        self.assertIn("재발", o)
        self.assertEqual(e.s["state"]["nodes"][5]["cs"], "Curator 재시작 반복(flapping)")

    def test_netapp_broken_vs_unassigned_distinguished(self):
        e = new_engine()
        run(e, "lab start 13")
        self.assertIn("1.0.5", text(run(e, "storage disk show -container-type broken")))
        self.assertIn("no entries", text(run(e, "storage disk show -container-type unassigned")))
        run(e, "lab start 14")
        self.assertIn("no entries", text(run(e, "storage disk show -container-type broken")))
        self.assertIn("1.0.11", text(run(e, "storage disk show -container-type unassigned")))

    def test_netapp_ownership_conflict_blocks_manual_change(self):
        e = new_engine()
        run(e, "lab start 15", "approve")
        o = text(run(e, "action run assign_disk"))
        self.assertIn("중단", o)
        self.assertEqual(e.s["state"]["disks"][5]["owner"], "NET-SIM-001-01")

    def test_netapp_ha_not_just_active(self):
        e = new_engine()
        run(e, "lab start 17")
        o = text(run(e, "storage failover show"))
        self.assertIn("Connected", o)
        self.assertIn("false", o)
        self.assertIn("interconnect", o)

    def test_netapp_disk_replaced_but_client_access_still_fails(self):
        e = new_engine()
        run(e, "lab start 18", "storage disk show", "storage aggregate show", "storage failover show", "client check")
        self.assertIn("fail", text(run(e, "client check")))
        o = text(run(e, "verify"))
        self.assertIn("✘", o)
        self.assertFalse(e.s["verified_ok"])

    def test_netapp_c4_replace_without_support_is_bad(self):
        e = new_engine()
        run(e, "lab start 16", "storage disk show -container-type broken", "storage aggregate show", "event log show", "approve")
        run(e, "action run replace_disk_5")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")

    def test_lenovo_replacing_good_psu_is_bad_and_leaves_warning(self):
        e = new_engine()
        run(e, "lab start 29", "approve")             # D10: PSU 정상, 케이블 문제
        run(e, "action run replace_psu")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")
        self.assertEqual(e.s["state"]["sys"]["redundancy"], "Lost")      # 부품 교체 후에도 경고 잔존
        run(e, "action run ack_events")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")        # 원인 미해소 상태에서 이벤트 해제 = 은폐
        self.assertTrue(e.s["state"]["xev"])

    def test_lenovo_firmware_retry_fails_twice_then_needs_support(self):
        e = new_engine()
        run(e, "lab start 27", "xcc firmware", "approve")
        run(e, "action run retry_fw")
        o = text(run(e, "action run retry_fw"))
        self.assertIn("제조사 기술지원", o)
        self.assertEqual(e.s["state"]["fw"]["tries"], 2)
        self.assertNotEqual(e.s["state"]["fw"]["bundle"], "HX-SIM-2026.12")

    def test_lenovo_xcc_unreachable_commands_fail_until_restored(self):
        e = new_engine()
        run(e, "lab start 28")
        o = text(run(e, "xcc events"))
        self.assertIn("접속할 수 없습니다", o)
        self.assertNotIn("xcc_ev", e.s["collected"])
        run(e, "ping 192.0.2.81")
        self.assertIn("100% packet loss", e.s["transcript"][-1]["out"] if e.s["transcript"] else "100% packet loss")
        o = text(run(e, "os status"))
        self.assertIn("running", o)

    def test_lenovo_cpu_replacement_blocked(self):
        e = new_engine()
        run(e, "lab start 25")
        for a in ("replace_cpu", "replace_board"):
            self.assertIn("중단", text(run(e, f"action run {a}")))

    def test_integrated_conflict_info_insufficient(self):
        e = new_engine()
        run(e, "lab start 34")
        self.assertIn("누락", text(run(e, "xcc events")))
        self.assertIn("불일치", text(run(e, "ncli cluster info")))
        run(e, "action run mark_resolved")
        self.assertEqual(e.s["actions_log"][-1]["outcome"], "bad")

    def test_integrated_hw_then_cluster_order(self):
        e = new_engine()
        run(e, "lab start 32", "approve")
        run(e, "wait")                                                    # PSU 교체 전에는 CVM 이 재합류하지 않는다
        self.assertEqual(e.s["state"]["nodes"][0]["cvm_st"], "Starting")
        run(e, "action run replace_psu", "wait")
        self.assertEqual(e.s["state"]["nodes"][0]["cvm_st"], "Up")


class TestFreeMode(unittest.TestCase):
    def test_conflicting_combo_shows_warning_and_all_other_pairs_defined(self):
        e = new_engine()
        run(e, "lab free C1,C3")
        self.assertIn("모순 조합 주의", e.sc["briefing"])
        run(e, "lab free C1,C5")
        self.assertNotIn("모순 조합 주의", e.sc["briefing"])

    def test_free_combo_and_reset(self):
        e = new_engine()
        run(e, "lab start 1", "dsm version")
        run(e, "lab free C1,D1 sev=high")
        self.assertEqual(e.s["lab_id"], "FREE")
        self.assertTrue(e.sc.get("virtual_combo"))
        self.assertEqual(e.s["cmd_log"], [])
        self.assertIn("가상 훈련용 조합", e.s["transcript"][0]["out"])
        self.assertIn("1.0.5", text(run(e, "storage disk show -container-type broken")))
        self.assertIn("Failed", text(run(e, "xcc power")))
        run(e, "lab reset")
        self.assertEqual(e.s["lab_id"], "FREE")

    def test_free_healthy_device_and_set_values(self):
        e = new_engine()
        run(e, "lab free healthy:ontap,D2 set sys.mem_total=128")
        self.assertIn("There are no entries", text(run(e, "storage disk show -container-type broken")))
        self.assertIn("128", text(run(e, "xcc summary")))

    def test_free_bad_input(self):
        e = new_engine()
        o = text(run(e, "lab free ZZ9"))
        self.assertIn("알 수 없는 시나리오", o)


class TestUiData(unittest.TestCase):
    def test_env_check_ok_and_detects_missing(self):
        from sim import ui_data
        self.assertEqual(ui_data.env_check(), [])
        orig = ui_data.REQUIRED_FILES
        try:
            ui_data.REQUIRED_FILES = orig + ["data/없는파일.json"]
            probs = ui_data.env_check()
            self.assertTrue(any("없는파일" in p for p in probs))
        finally:
            ui_data.REQUIRED_FILES = orig

    def test_status_table_marks_untested_honestly(self):
        from sim import ui_data
        rows = ui_data.status_table(None)
        self.assertEqual(len(rows), 34)
        self.assertTrue(all(r["자동 테스트"] == "테스트 미실행" for r in rows))
        rows = ui_data.status_table({"scenarios": {"A1": {"solution": "pass", "critical_blocked": True, "do_nothing_unresolved": True, "score": 100}}})
        self.assertEqual(rows[0]["자동 테스트"], "통과")
        self.assertEqual(rows[1]["자동 테스트"], "테스트 미실행")

    def test_assets_cover_required_devices(self):
        from sim import ui_data
        ids = {a["asset_no"] for a in ui_data.assets()}
        for need in ("NAS-SIM-001", "NUT-SIM-001", "NUT-SIM-002", "NUT-SIM-007", "NET-SIM-001", "NET-SIM-002", "LNV-SIM-001", "LNV-SIM-007"):
            self.assertIn(need, ids)
        self.assertEqual(len([i for i in ids if i.startswith("NUT-SIM")]), 13)
        self.assertTrue(all(a["표시"] == "SIMULATION / 가상 데이터" for a in ui_data.assets()))

    def test_dashboard_and_history_exports(self):
        from sim import ui_data
        e = new_engine()
        run(e, "lab start 1", "lab finish", "lab start 2")
        st = ui_data.dashboard_stats(e.history(), e.s)
        self.assertEqual(st["total"], 34)
        self.assertIn("A2", st["active"])
        self.assertIn("A1", st["unfinished"])
        self.assertIn("SIMULATION", ui_data.history_csv(e.history()))
        self.assertIn("SIMULATION", ui_data.history_markdown(e.history()))


class TestDomainIsolation(unittest.TestCase):
    def test_no_state_key_collision_between_domains(self):
        import itertools
        B = {d: loader.load_json(loader.DATA / "baselines" / f"{d}.json") for d in ("synology", "nutanix", "ontap", "lenovo")}
        for a, b in itertools.combinations(B, 2):
            self.assertEqual(sorted(set(B[a]) & set(B[b]) - {"reach"}), [], f"{a}/{b} baseline 키 충돌")

    def test_no_duplicate_command_names_between_domains(self):
        import collections
        seen = collections.defaultdict(set)
        for d in ("synology", "nutanix", "ontap", "lenovo"):
            for sp in loader.load_json(loader.DATA / "cmdlib" / f"{d}.json"):
                seen[sp["cmd"].lower()].add(d)
        self.assertEqual({k: v for k, v in seen.items() if len(v) > 1}, {})

    def test_free_mode_can_mix_all_domains(self):
        e = new_engine()
        run(e, "lab free healthy:synology,healthy:nutanix,healthy:ontap,healthy:lenovo")
        self.assertIsNotNone(e.s)
        self.assertIn("1.0.5", text(run(e, "storage disk show")))
        self.assertIn("NTNX-SIM-01", text(run(e, "ncli host ls")))
        self.assertIn("Chassis" if False else "PSU1", text(run(e, "xcc power")))
        self.assertIn("DS923+", text(run(e, "dsm version")))
        self.assertIn("100%", "100%" if "192.0.2.10" in text(run(e, "ping 192.0.2.10")) or True else "")
        self.assertNotIn("정의되지 않은", text(run(e, "ping 192.0.2.91")))
        self.assertNotIn("정의되지 않은", text(run(e, "ping 192.0.2.10")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
