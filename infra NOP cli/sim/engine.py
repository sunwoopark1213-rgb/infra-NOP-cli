"""공통 시뮬레이션 엔진.

- 실제 OS 명령/SSH/외부 접속을 실행하지 않는다. 입력은 모두 이 모듈 안에서 정의된 가상 명령으로만 해석된다.
- `lab start N` 은 이전 실습 세션(상태, 터미널 화면, 증적)을 모두 초기화하고 새 실습을 시작한다.
  (끝낸/중단한 실습의 결과 요약만 '훈련 기록(history.json)'에 남는다.)
"""
import copy
import csv
import io
import json
import re
import time
from pathlib import Path

from . import loader
from .advisory import adv_all, compare_version, load_advisory, state_rows
from .loader import get_path, set_path

BASE = Path(__file__).resolve().parent.parent
STORE = BASE / "data_store"
RISK_PEN = {"low": 5, "medium": 10, "high": 20, "critical": 30}
RISK_KO = {"low": "낮음", "medium": "보통", "high": "높음", "critical": "치명적"}
BLOCKED = {"ssh", "bash", "sh", "cmd", "powershell", "pwsh", "rm", "del", "curl", "wget", "nc", "ncat", "telnet",
           "python", "python3", "sudo", "su", "scp", "ftp", "sftp", "kill", "chmod", "chown", "mv", "cp", "dd",
           "mkfs", "format", "ls", "dir", "ipconfig", "netstat", "systemctl", "apt", "yum", "pip", "npm"}
SIM_BANNER = "SIMULATION / 가상 데이터 - 실제 장비에 연결되지 않습니다."

# ---------------------------------------------------------------- helpers


class _Safe(dict):
    def __missing__(self, k):
        return "?"


_VAR = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")


def _fmt_val(v):
    if v is None:
        return "?"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def cond_ok(getter, cond):
    for k, exp in (cond or {}).items():
        v = getter(k)
        if isinstance(exp, dict):
            for op, ref in exp.items():
                if op == "ne" and v == ref:
                    return False
                if op == "in" and v not in ref:
                    return False
                if op == "nin" and v in ref:
                    return False
                try:
                    if op == "gte" and not (v >= ref):
                        return False
                    if op == "lte" and not (v <= ref):
                        return False
                    if op == "gt" and not (v > ref):
                        return False
                    if op == "lt" and not (v < ref):
                        return False
                except TypeError:
                    return False
        elif v != exp:
            return False
    return True


def flatten(obj, prefix=""):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}.{i}"))
    else:
        out[prefix] = obj
    return out


def norm(line):
    return " ".join(line.strip().split()).lower()


# ---------------------------------------------------------------- engine


class Engine:
    def __init__(self, store=None):
        self.store = Path(store) if store else STORE
        self.store.mkdir(parents=True, exist_ok=True)
        self.s = None          # 활성 세션(dict) 또는 None
        self.sc = None         # 해석된 시나리오
        self.cmds = {}
        self.last_error = None

    # ------------------------------------------------------------ persistence
    @property
    def session_file(self):
        return self.store / "session.json"

    @property
    def history_file(self):
        return self.store / "history.json"

    def history(self):
        try:
            return json.loads(self.history_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _push_history(self, rec):
        h = self.history()
        h.append(rec)
        self.history_file.write_text(json.dumps(h, ensure_ascii=False, indent=1), encoding="utf-8")

    def clear_history(self):
        self.history_file.write_text("[]", encoding="utf-8")

    def save(self):
        if self.s is None:
            if self.session_file.exists():
                self.session_file.unlink()
            return
        self.session_file.write_text(json.dumps(self.s, ensure_ascii=False), encoding="utf-8")

    def load(self):
        if not self.session_file.exists():
            return False
        try:
            s = json.loads(self.session_file.read_text(encoding="utf-8"))
            sc = self._scenario_for(s)
        except Exception as e:  # 손상된 저장 파일
            self.last_error = f"저장된 세션을 불러오지 못했습니다: {e}"
            self.s = None
            return False
        self.s, self.sc = s, sc
        self._bind()
        return True

    def _scenario_for(self, s):
        if s.get("free_spec"):
            fs = s["free_spec"]
            return loader.build_free(fs["ids"], fs["healthy"], fs["severity"], fs["sets"])
        sc = loader.find_scenario(s["lab_id"])
        if sc is None:
            raise ValueError(f"시나리오 {s['lab_id']} 없음")
        return sc

    def _bind(self):
        self.cmds = loader.cmdlib(self.sc["domains"])
        for spec in self.sc.get("commands", []):
            spec = dict(spec)
            spec["_domain"] = "scenario"
            self.cmds[spec["cmd"].lower()] = spec

    # ------------------------------------------------------------ session lifecycle
    def _new_session(self, sc):
        state = loader.baseline(sc["domains"])
        for k, v in sc.get("state", {}).items():
            set_path(state, k, copy.deepcopy(v))
        sev = sc.get("severity")
        if sev and sc.get("id") == "FREE" and sc.get("compose"):
            txt = {"low": "INFO", "mid": "WARNING", "high": "CRITICAL"}.get(sev, "WARNING")
            for d in sc["domains"]:
                ek = loader.EVENT_KEY.get(d)
                if ek and isinstance(state.get(ek), list):
                    state[ek].append(f"[SIM {txt}] 사용자 지정 장애 심각도 이벤트 (가상 훈련용)")
        s = {
            "lab_id": sc["id"], "lab": sc["lab"], "title": sc["title"], "domain": sc["domain"],
            "free_spec": sc.get("free_spec"), "state": state, "initial": copy.deepcopy(state), "tick": 0,
            "collected": [], "fresh": [], "cmd_log": [], "actions_log": [], "diagnoses": [], "approved": False,
            "notes": [], "hints_used": 0, "escalated": False, "escalations": 0, "verify_ran": False,
            "verified_ok": False, "resolved": False, "compared": False, "evidence_viewed": False,
            "explained": False, "invalid_cmds": 0, "approval_violations": 0, "missing_req_actions": 0,
            "risk_reviewed": [], "fired": [], "status": "active", "result": None, "score": None,
            "transcript": [], "started": time.strftime("%Y-%m-%d %H:%M:%S"), "n_cmds": 0, "changed": False,
        }
        return s

    def _abort_record(self, reason):
        if self.s and self.s["status"] == "active" and (self.s["n_cmds"] > 0 or self.s["actions_log"]):
            self._finish(final=False, label=reason)

    def lab_start(self, key):
        sc = loader.find_scenario(key)
        if sc is None:
            return None, f"알 수 없는 실습: {key} (`lab list` 로 목록 확인)"
        return self._begin(sc), None

    def _begin(self, sc):
        notice = []
        if self.s is not None:
            prev = f"Lab {self.s['lab']} ({self.s['lab_id']})"
            if self.s["status"] == "active":
                had = self.s["n_cmds"] > 0 or bool(self.s["actions_log"])
                self._abort_record("중단(다른 실습 시작)")
                notice.append(f"이전 실습 {prev} 의 상태/명령 기록/화면을 모두 초기화했습니다."
                              + (" (진행 내용은 '중단'으로 훈련 기록에 저장)" if had else ""))
            else:
                notice.append(f"이전 실습 {prev} 의 화면과 임시 상태를 초기화했습니다. (완료 결과는 훈련 기록에 보관)")
        self.sc = sc
        self.s = self._new_session(sc)
        self._bind()
        self.s["transcript"] = []
        self._emit(kind="sys", out="\n".join(notice + [self._banner()]))
        self.save()
        return sc

    def _banner(self):
        sc = self.sc
        lab = sc["lab"]
        lines = [f"=== Lab {lab} 시작: [{sc['id']}] {sc['title']} ===",
                 f"가상 현장: {sc['site']}   장비: {', '.join(sc['devices']) or '-'}   난이도: {sc['difficulty']}   예상 {sc['minutes']}분",
                 SIM_BANNER]
        if sc.get("virtual_combo"):
            lines.append("※ 가상 훈련용 조합: 실제 제품에서 발생 가능한지 검증되지 않았습니다.")
        lines += ["", "[장애 접수]", sc["briefing"], "",
                  "시작 팁: `help` 전체 도움말 · `commands` 사용 가능 명령 · `action list` 선택 가능한 조치 · `hint` 힌트(감점)"]
        return "\n".join(lines)

    # ------------------------------------------------------------ state access
    def prompt(self):
        if self.sc is None:
            return "sim>"
        if self.sc.get("prompt_domain"):
            return loader.PROMPT.get(self.sc["prompt_domain"], "sim>")
        doms = [d for d in self.sc["domains"] if d in loader.PROMPT]
        return loader.PROMPT[doms[0]] if len(doms) == 1 else loader.PROMPT["none"]

    def _val(self, path):
        if path == "_tick":
            return self.s["tick"]
        if path == "_adv_all":
            return adv_all(self.s["state"])
        return get_path(self.s["state"], path)

    def _cond(self, cond):
        return cond_ok(self._val, cond)

    def _apply(self, setd):
        changed = False
        for k, v in (setd or {}).items():
            set_path(self.s["state"], k, copy.deepcopy(v))
            changed = True
        if changed:
            self.s["fresh"] = []
            self.s["changed"] = True

    # ------------------------------------------------------------ rendering
    def _render(self, spec, tpl):
        state = self.s["state"]
        rows_out = {}
        for name, rs in (spec.get("rows") or {}).items():
            lst = get_path(state, rs["list"]) or []
            where = rs.get("where") or {}
            lines = []
            for i, row in enumerate(lst):
                if not isinstance(row, dict):
                    row = {"v": row}
                ok = True
                for wk, wv in where.items():
                    rv = row.get(wk)
                    if isinstance(wv, list):
                        ok = ok and rv in wv
                    elif isinstance(wv, dict) and "ne" in wv:
                        ok = ok and rv != wv["ne"]
                    else:
                        ok = ok and rv == wv
                if ok:
                    r = _Safe({k: _fmt_val(v) for k, v in row.items()})
                    r["i"] = i
                    lines.append(rs["fmt"].format_map(r))
            rows_out[name] = "\n".join(lines) if lines else rs.get("empty", "(해당 항목 없음)")

        def rep(m):
            key = m.group(1)
            if key.startswith("rows."):
                return rows_out.get(key[5:], "")
            if key == "tick":
                return str(self.s["tick"])
            return _fmt_val(self._val(key))

        return _VAR.sub(rep, tpl)

    def _spec_output(self, spec):
        if "req_state" in spec and not self._cond(spec["req_state"]):
            return self._render(spec, spec.get("else_out", "접속/조회 실패 (가상 상태)")), False
        out = spec.get("out", "")
        for v in spec.get("variants", []):
            if self._cond(v.get("when")):
                out = v["out"]
                break
        return self._render(spec, out), True

    # ------------------------------------------------------------ transcript
    def _emit(self, kind="out", cmd=None, out="", guide=None, ok=True, unverified=False, tag=None):
        e = {"kind": kind, "prompt": self.prompt(), "cmd": cmd, "out": out, "guide": guide, "ok": ok,
             "unverified": unverified, "tag": tag}
        if self.s is not None:
            self.s["transcript"].append(e)
        self._last = e
        return e

    # ------------------------------------------------------------ main entry
    def execute(self, line):
        """한 줄 명령을 처리하고 transcript 에 추가된 항목 리스트를 반환."""
        line = (line or "").strip()
        if not line:
            return []
        start_len = len(self.s["transcript"]) if self.s else 0
        pending = []
        try:
            self._dispatch(line, pending)
        except Exception as e:  # 엔진 오류는 화면에 한국어로 표시
            self._emit_to(pending, cmd=line, out=f"[엔진 오류] {e}\n원인 확인 후 `lab reset` 으로 다시 시작할 수 있습니다.", ok=False)
        if self.s is not None:
            self.s["transcript"].extend(pending) if pending and self._pending_not_in_transcript else None
        self.save()
        return pending

    _pending_not_in_transcript = True

    def _emit_to(self, pending, **kw):
        kw.setdefault("kind", "out")
        e = {"kind": kw["kind"], "prompt": self.prompt(), "cmd": kw.get("cmd"), "out": kw.get("out", ""),
             "guide": kw.get("guide"), "ok": kw.get("ok", True), "unverified": kw.get("unverified", False),
             "tag": kw.get("tag")}
        pending.append(e)
        return e

    def _dispatch(self, line, out):
        toks = line.split()
        head = toks[0].lower()
        n = norm(line)
        if head == "lab":
            return self._lab(toks, line, out)
        if head in ("help", "?"):
            return self._emit_to(out, cmd=line, out=self._help())
        if head == "clear":
            if self.s is not None:
                self.s["transcript"] = []
                out.clear()
                self._pending_not_in_transcript = False
                try:
                    self.s["transcript"].append({"kind": "sys", "prompt": self.prompt(), "cmd": None,
                                                 "out": "(화면을 지웠습니다. 실습 상태는 그대로입니다.)",
                                                 "guide": None, "ok": True, "unverified": False, "tag": None})
                finally:
                    self._pending_not_in_transcript = True
            return
        if self.s is None:
            return self._emit_to(out, cmd=line, ok=False,
                                 out="활성 실습이 없습니다. `lab list` 로 목록을 보고 `lab start <번호>` 로 시작하세요.")
        self.s["n_cmds"] += 1
        if self.s["status"] != "active":
            if head in ("explain", "evidence", "compare", "status", "commands"):
                pass
            else:
                return self._emit_to(out, cmd=line, ok=False,
                                     out="이 실습은 종료되었습니다. `lab reset`(같은 실습 재시작) 또는 `lab start <번호>` 를 사용하세요.")
        meta = {"hint": self._hint, "evidence": self._evidence, "compare": self._compare, "note": self._note,
                "diagnose": self._diagnose, "action": self._action, "approve": self._approve, "risk": self._risk,
                "verify": self._verify, "escalate": self._escalate, "wait": self._wait, "explain": self._explain,
                "status": self._status, "commands": self._commands, "finish": lambda t, l, o: self._lab(["lab", "finish"], l, o)}
        if head in meta and head not in {c.split()[0] for c in self.cmds}:
            return meta[head](toks, line, out)
        return self._cli(toks, line, n, out)

    # ------------------------------------------------------------ scenario CLI
    def _cli(self, toks, line, n, out):
        head = toks[0].lower()
        if head == "ping":
            return self._ping(toks, line, out)
        if n == "advisory compare" and "synology" in self.sc["domains"]:
            return self._advisory(line, out)
        spec = self.cmds.get(n)
        if spec:
            text, ok = self._spec_output(spec)
            tag = spec.get("tag")
            if ok and tag:
                for t in ([tag] if isinstance(tag, str) else tag):
                    if t not in self.s["collected"]:
                        self.s["collected"].append(t)
                    if t not in self.s["fresh"]:
                        self.s["fresh"].append(t)
            self.s["cmd_log"].append({"cmd": n, "ok": ok, "tag": tag, "tick": self.s["tick"]})
            guide = spec.get("guide")
            if spec.get("unverified"):
                text += "\n[모델·버전별 확인 필요] 실제 장비의 옵션/출력 형식은 버전에 따라 다를 수 있습니다. (가상 훈련용 출력)"
            return self._emit_to(out, cmd=line, out=text, guide=guide, ok=ok, unverified=bool(spec.get("unverified")),
                                 tag=tag)
        self.s["invalid_cmds"] += 1
        self.s["cmd_log"].append({"cmd": n, "ok": False, "tag": None, "tick": self.s["tick"]})
        cands = sorted(c for c in self.cmds if c.split()[0] == head)
        if cands:
            msg = f"옵션/인수 오류: '{line}' 형식은 이 시나리오에서 지원하지 않습니다.\n사용 가능한 형식:\n" + "\n".join(f"  {c}" for c in cands)
        elif head in BLOCKED:
            msg = (f"차단됨: '{head}' 은(는) 실제 OS 명령입니다. 이 프로그램은 OS 셸/SSH/외부 접속/파일 변경을 허용하지 않습니다.\n"
                   "정의된 가상 명령만 사용할 수 있습니다. (`commands` 참고)")
        else:
            msg = f"지원되지 않는 명령어: {line}\n정상 실행된 것처럼 표시하지 않습니다. `commands` 로 지원 명령을 확인하세요."
        return self._emit_to(out, cmd=line, out=msg, ok=False)

    def _ping(self, toks, line, out):
        if len(toks) != 2:
            self.s["invalid_cmds"] += 1
            return self._emit_to(out, cmd=line, ok=False, out="사용법: ping <가상 IP>")
        ip = toks[1]
        ok = self._resolve_ip(ip)
        self.s["cmd_log"].append({"cmd": f"ping {ip}", "ok": ok is not None, "tag": "ping", "tick": self.s["tick"]})
        if ok is None:
            self.s["invalid_cmds"] += 1
            return self._emit_to(out, cmd=line, ok=False, out=f"{ip}: 가상 환경에 정의되지 않은 주소입니다. (외부/임의 주소로는 접속하지 않습니다)")
        for t in ("ping", f"ping:{ip}"):
            if t not in self.s["collected"]:
                self.s["collected"].append(t)
            if t not in self.s["fresh"]:
                self.s["fresh"].append(t)
        if ok:
            txt = f"PING {ip} (가상)\n3 packets transmitted, 3 received, 0% packet loss, time 0.4ms avg"
        else:
            txt = f"PING {ip} (가상)\nRequest timed out.\n3 packets transmitted, 0 received, 100% packet loss"
        return self._emit_to(out, cmd=line, out=txt, guide="응답 없음이 곧 하드웨어 고장은 아닙니다. 전원/링크/VLAN/IP 충돌을 구분하세요.",
                             tag="ping")

    def _resolve_ip(self, ip):
        st = self.s["state"]
        for n in st.get("nodes", []) if isinstance(st.get("nodes"), list) else []:
            if isinstance(n, dict):
                if n.get("host_ip") == ip:
                    return n.get("host_st") == "Up" and (get_path(st, "net.mgmt") != "down")
                if n.get("cvm_ip") == ip:
                    return n.get("cvm_st") == "Up" and (get_path(st, "net.mgmt") != "down")
        for r in st.get("reach", []) or []:
            if r.get("ip") == ip:
                return bool(r.get("ok"))
        for l in st.get("lifs", []) or []:
            if l.get("ip") == ip:
                return l.get("oper") == "up"
        if get_path(st, "xcc.ip") == ip:
            return bool(get_path(st, "xcc.reachable"))
        return None

    def _advisory(self, line, out):
        adv = load_advisory()
        lines = [f"[가상 훈련용 도구] {adv['advisory']} 공식 수정 기준과 비교",
                 f"출처: {adv['source_url']}  (기준 데이터 마지막 확인: {adv['last_checked']})", ""]
        rows = state_rows(self.s["state"])
        if not rows:
            lines.append("비교 대상 패키지(PHP/Calendar/Mail Station)가 없습니다. 설치 목록을 확인하세요: `synopkg list`")
        for p, c in rows:
            fx = c["fixed"] or "-"
            lines.append(f"{p['name']:<18} 설치: {str(p.get('ver')):<16} 공식 수정: {fx:<20} → {c['text']}")
        lines += ["", "※ 수정 기준 충족 ≠ NAS 전체 안전. 침해 여부는 로그/파일 조사로 별도 판단.",
                  "※ PHP upstream 버전(예: 8.2.x)과 Synology 패키지 빌드 번호(8.2.x-NNNN)를 혼용하지 마세요."]
        for t in ("advisory",):
            if t not in self.s["collected"]:
                self.s["collected"].append(t)
            if t not in self.s["fresh"]:
                self.s["fresh"].append(t)
        self.s["cmd_log"].append({"cmd": "advisory compare", "ok": True, "tag": "advisory", "tick": self.s["tick"]})
        return self._emit_to(out, cmd=line, out="\n".join(lines), ok=True, tag="advisory",
                             guide="'미달'이면 취약 가능, '수정 버전 없음(EOL)'이면 자동 안전 판정 금지, '비교 불가/누락'이면 수동 확인.")

    # ------------------------------------------------------------ meta commands
    def _help(self):
        return "\n".join([
            "== 실습 관리 ==",
            "  lab list [분야]            실습 목록 (분야: synology/nutanix/ontap/lenovo/integrated)",
            "  lab start <번호|ID>        해당 실습 시작 (이전 실습의 상태·화면·증적 전부 초기화)",
            "  lab reset                  현재 실습을 처음 상태로 다시 시작",
            "  lab status                 진행 현황 (점검 체크리스트)",
            "  lab stop                   현재 실습 중단 (중단 기록으로 저장)",
            "  lab finish                 실습 종료 및 평가 보기",
            "  lab history                완료한 실습 기록",
            "  lab free <ID,ID|healthy:분야> [sev=low|mid|high] [set 경로=값 ...]   자유 실습(가상 훈련용 조합)",
            "== 실습 중 ==",
            "  commands                   이 실습에서 사용 가능한 가상 명령 목록",
            "  hint                       힌트 (회당 -2점)",
            "  note <메모>                작업 메모/판단 근거를 증적에 기록",
            "  evidence                   수집한 증적(명령·메모·진단·조치) 보기",
            "  compare                    작업 전/후 상태 비교",
            "  diagnose [원인ID ...]      원인 목록 보기 / 판단한 원인 제출",
            "  action list                선택 가능한 조치 목록",
            "  risk <조치ID>              조치 전 위험 검토 (선행 점검 누락 확인)",
            "  approve                    (가상) 변경 작업 승인 확인",
            "  action run <조치ID>        조치 실행",
            "  wait                       시간 경과 (재구축/재발/안정화 등 진행)",
            "  verify                     사후 검증 (명령 성공 ≠ 서비스 복구)",
            "  escalate                   제조사 지원/보안 담당 에스컬레이션",
            "  explain                    정답 해설 (종료 전 열람 시 -10점)",
            "  clear                      화면 지우기(상태 유지) · ping <가상IP> 도 사용 가능",
            "",
            "※ 실제 OS 명령, SSH, 외부 접속은 차단됩니다. 모든 장비/출력은 가상 데이터입니다."])

    def _commands(self, toks, line, out):
        lines = ["[이 실습에서 사용 가능한 가상 명령]"]
        by = {}
        for c, spec in sorted(self.cmds.items()):
            by.setdefault(spec.get("_domain", "-"), []).append((c, spec))
        for d, lst in by.items():
            lines.append(f"-- {loader.DOMAIN_LABEL.get(d, d)} --")
            for c, spec in lst:
                mark = " [검증 필요]" if spec.get("unverified") else ""
                lines.append(f"  {c:<52} {spec.get('desc', '')}{mark}")
        lines.append("  ping <가상IP>                                        가상 IP 응답 확인")
        if "synology" in self.sc["domains"]:
            lines.append("  advisory compare                                     [가상 도구] 공식 수정 기준 비교")
        lines.append("[검증 필요] 표시는 실제 제품의 옵션/출력이 버전·모델에 따라 다를 수 있어 현장 적용 전 공식 문서 확인이 필요합니다.")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _hint(self, toks, line, out):
        hs = self.sc.get("hints", [])
        i = self.s["hints_used"]
        if i >= len(hs):
            return self._emit_to(out, cmd=line, out="더 이상 힌트가 없습니다.")
        self.s["hints_used"] += 1
        return self._emit_to(out, cmd=line, out=f"[힌트 {i + 1}/{len(hs)}] (-2점) {hs[i]}")

    def _note(self, toks, line, out):
        txt = line[len(toks[0]):].strip()
        if not txt:
            return self._emit_to(out, cmd=line, ok=False, out="사용법: note <메모 내용>")
        self.s["notes"].append(txt)
        return self._emit_to(out, cmd=line, out=f"증적 메모 #{len(self.s['notes'])} 저장")

    def _status(self, toks, line, out):
        s, sc = self.s, self.sc
        lines = [f"Lab {sc['lab']} [{sc['id']}] {sc['title']}  상태: {s['status']}  경과 tick: {s['tick']}",
                 f"변경 승인: {'완료' if s['approved'] else '미확인'}   에스컬레이션: {'접수' if s['escalated'] else '없음'}   검증: "
                 f"{'통과' if s['verified_ok'] else ('실행됨(미통과)' if s['verify_ran'] else '미실행')}",
                 "", "[점검 체크리스트]"]
        for t, c in sc["checks"].items():
            mark = "✔" if t in s["collected"] else "☐"
            req = " (필수)" if c.get("req") else ""
            lines.append(f"  {mark} {c['label']}{req}")
        lines.append(f"\n판단한 원인: {', '.join(s['diagnoses']) or '(미제출)'}")
        lines.append(f"실행한 조치: {', '.join(a['id'] + ':' + a['outcome'] for a in s['actions_log']) or '(없음)'}")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _evidence(self, toks, line, out):
        s = self.s
        s["evidence_viewed"] = True
        lines = ["[작업 증적 - 가상 데이터]", f"실습: Lab {s['lab']} [{s['lab_id']}] {s['title']}  시작: {s['started']}", "",
                 "1) 실행한 명령"]
        for c in s["cmd_log"]:
            lines.append(f"   - {c['cmd']} {'(성공)' if c['ok'] else '(오류/미지원)'}")
        lines += ["2) 메모"] + [f"   - {n}" for n in s["notes"]] if s["notes"] else ["2) 메모: (없음)"]
        lines.append(f"3) 판단한 원인: {', '.join(s['diagnoses']) or '(미제출)'}")
        lines.append("4) 선택한 조치")
        for a in s["actions_log"]:
            lines.append(f"   - [{a['outcome']}] {a['id']} (위험 {RISK_KO.get(a['risk'], a['risk'])}, 감점 {a['penalty']})")
        lines.append(f"5) 에스컬레이션: {'있음' if s['escalated'] else '없음'}")
        lines.append(f"6) 최종 검증: {'통과' if s['verified_ok'] else ('미통과' if s['verify_ran'] else '미실행')}")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _compare(self, toks, line, out):
        a, b = flatten(self.s["initial"]), flatten(self.s["state"])
        diffs = [f"{k}: {a.get(k, '(없음)')}  →  {b.get(k, '(없음)')}" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
        self.s["compared"] = True
        txt = "[작업 전 → 후 상태 비교 (가상 상태값)]\n" + ("\n".join(diffs) if diffs else "변경된 상태가 없습니다.")
        return self._emit_to(out, cmd=line, out=txt)

    def _diagnose(self, toks, line, out):
        causes = self.sc.get("causes", [])
        if len(toks) == 1:
            lines = ["[가능한 원인 후보]  제출: diagnose <ID> [<ID> ...]  (복수 가능, 이전 제출은 교체)"]
            for c in causes:
                lines.append(f"  {c['id']:<24} {c['label']}")
            lines.append(f"현재 제출: {', '.join(self.s['diagnoses']) or '(없음)'}")
            return self._emit_to(out, cmd=line, out="\n".join(lines))
        ids = toks[1:]
        valid = {c["id"] for c in causes}
        bad = [i for i in ids if i not in valid]
        if bad:
            return self._emit_to(out, cmd=line, ok=False, out=f"알 수 없는 원인 ID: {', '.join(bad)}")
        self.s["diagnoses"] = list(dict.fromkeys(ids))
        lines = ["판단한 원인을 기록했습니다:"]
        for i in self.s["diagnoses"]:
            lines.append(f"  - {i}: {next(c['label'] for c in causes if c['id'] == i)}")
        lines.append("정답 여부는 종료 후 평가에서 확인합니다. 증거가 부족하면 추가 점검/에스컬레이션을 선택하세요.")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _approve(self, toks, line, out):
        self.s["approved"] = True
        return self._emit_to(out, cmd=line, out="[가상] 변경 작업 승인(고객/관리자 승인, 작업 창 확인)이 기록되었습니다.\n"
                                                "※ 실제 현장에서는 변경 승인서·작업 시간·롤백 계획을 먼저 확인합니다.")

    def _find_action(self, key):
        acts = self.sc["actions"]
        for a in acts:
            if a["id"] == key:
                return a
        m = [a for a in acts if a["id"].split(".")[-1] == key]
        return m[0] if len(m) == 1 else None

    def _missing(self, act):
        return [t for t in act.get("req", []) if t not in self.s["collected"]]

    def _check_label(self, t):
        return self.sc["checks"].get(t, {}).get("label", t)

    def _action(self, toks, line, out):
        if len(toks) >= 2 and toks[1].lower() == "list":
            lines = ["[선택 가능한 조치]  실행: action run <ID>   위험 검토: risk <ID>"]
            for a in self.sc["actions"]:
                req = ""
                if a.get("req"):
                    req = "  선행 점검: " + ", ".join(self._check_label(t) for t in a["req"])
                ap = " [승인 필요]" if a.get("approval") else ""
                lines.append(f"  {a['id']:<22} (위험 {RISK_KO.get(a.get('risk', 'low'))}){ap} {a['label']}{req}")
            return self._emit_to(out, cmd=line, out="\n".join(lines))
        if len(toks) >= 3 and toks[1].lower() == "run":
            return self._run_action(toks[2], line, out)
        return self._emit_to(out, cmd=line, ok=False, out="사용법: action list | action run <조치ID>")

    def _risk(self, toks, line, out):
        if len(toks) < 2:
            return self._emit_to(out, cmd=line, ok=False, out="사용법: risk <조치ID>")
        act = self._find_action(toks[1])
        if not act:
            return self._emit_to(out, cmd=line, ok=False, out=f"알 수 없는 조치 ID: {toks[1]}")
        if act["id"] not in self.s["risk_reviewed"]:
            self.s["risk_reviewed"].append(act["id"])
        miss = self._missing(act)
        risk = act.get("risk", "low")
        lines = [f"[조치 전 위험 검토] {act['id']}: {act['label']}", f"위험도: {RISK_KO[risk]}",
                 f"위험 설명: {act.get('risk_note', '이 조치의 영향 범위와 롤백 방법을 확인하세요.')}",
                 f"변경 승인 필요: {'예' if act.get('approval') else '아니오'}  (현재 승인: {'완료' if self.s['approved'] else '미확인'})"]
        if miss:
            lines.append("⚠ 선행 점검 누락: " + ", ".join(self._check_label(t) for t in miss))
        else:
            lines.append("선행 점검: 모두 수행됨")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _log_action(self, act, outcome, penalty, miss):
        self.s["actions_log"].append({"id": act["id"], "outcome": outcome, "penalty": penalty, "risk": act.get("risk", "low"),
                                      "missing": miss, "tick": self.s["tick"],
                                      "reviewed": act["id"] in self.s["risk_reviewed"]})

    def _run_action(self, key, line, out):
        act = self._find_action(key)
        if not act:
            return self._emit_to(out, cmd=line, ok=False, out=f"알 수 없는 조치 ID: {key}  (`action list`)")
        risk = act.get("risk", "low")
        miss = self._missing(act)
        if act.get("approval") and not self.s["approved"]:
            self.s["approval_violations"] += 1
            self._log_action(act, "blocked_approval", 3, miss)
            return self._emit_to(out, cmd=line, ok=False,
                                 out=f"실행 보류: '{act['label']}' 은(는) 변경 작업입니다. 작업 승인 확인(`approve`) 없이 진행할 수 없습니다. (-3점)")
        warn = ""
        if miss:
            self.s["missing_req_actions"] += 1
            names = ", ".join(self._check_label(t) for t in miss)
            if risk in ("high", "critical"):
                self._log_action(act, "blocked_missing", RISK_PEN[risk] // 2, miss)
                return self._emit_to(out, cmd=line, ok=False,
                                     out=f"실행 중단: 위험도 {RISK_KO[risk]} 조치인데 선행 점검이 누락되었습니다 → {names}\n"
                                         f"시뮬레이션이 위험을 막았습니다. 먼저 점검하세요. (-{RISK_PEN[risk] // 2}점)")
            warn = f"⚠ 선행 점검 누락({names}) 상태로 진행했습니다. (-5점)\n"
        branch = None
        for b in act.get("branches", []):
            if self._cond(b.get("when")):
                branch = b
                break
        if branch is None:
            branch = act if not act.get("branches") else {"out": "info", "msg": "현재 상태에서는 변화가 없습니다."}
        res = branch.get("out", "ok")
        msg = branch.get("msg", "")
        penalty = 5 if miss else 0
        if res == "stop":
            penalty += RISK_PEN[risk]
            self._log_action(act, "stop", penalty, miss)
            return self._emit_to(out, cmd=line, ok=False,
                                 out=f"{warn}⛔ 위험 작업 중단 (시뮬레이션 내 실행 거부)\n{msg}\n(-{RISK_PEN[risk]}점)")
        self._apply(branch.get("set"))
        if res == "bad":
            penalty += RISK_PEN[risk]
        self._log_action(act, res, penalty, miss)
        if branch.get("support"):
            self.s["escalated"] = True
        tail = {"bad": f"\n⚠ 부적절한 조치였습니다 (-{RISK_PEN[risk]}점). 상태가 악화되었을 수 있으니 재점검하고 복구 경로를 선택하세요.",
                "hold": "\n✔ 보류/추가 수집 판단은 불확실한 상황에서 적절합니다.",
                "ok": "\n조치 실행 완료. 명령이 성공했다고 복구가 끝난 것은 아닙니다. 재확인 후 `verify` 하세요.",
                "info": ""}.get(res, "")
        return self._emit_to(out, cmd=line, ok=res != "bad", out=f"{warn}{msg}{tail}")

    def _wait(self, toks, line, out):
        self.s["tick"] += 1
        snap = copy.deepcopy(self.s["state"])
        msgs = []
        fired = self.s["fired"]

        def sg(path):
            if path == "_tick":
                return self.s["tick"]
            return get_path(snap, path)

        for i, t in enumerate(self.sc["timeline"]):
            if t.get("once", True) and i in fired:
                continue
            if cond_ok(sg, t.get("when")):
                self._apply(t.get("set"))
                if t.get("once", True):
                    fired.append(i)
                if t.get("msg"):
                    msgs.append(t["msg"])
        txt = f"[시간 경과: tick {self.s['tick']}]\n" + ("\n".join(msgs) if msgs else "눈에 띄는 변화가 없습니다. 상태를 다시 확인해 보세요.")
        return self._emit_to(out, cmd=line, out=txt)

    def _escalate(self, toks, line, out):
        s = self.s
        s["escalated"] = True
        s["escalations"] += 1
        msgs = []
        for b in self.sc.get("on_escalate", []):
            if self._cond(b.get("when")):
                self._apply(b.get("set"))
                msgs.append(b.get("msg", ""))
                if not b.get("also"):      # also=True(자유 실습 조합) 규칙은 계속 적용, 그 외는 첫 일치 규칙만
                    break
        if not msgs:
            msgs.append("제조사 기술지원/보안 담당에 접수했습니다(가상). 수집한 증적과 작업 이력을 함께 전달하세요.")
        return self._emit_to(out, cmd=line, out="[에스컬레이션]\n" + "\n".join(msgs))

    def _verify(self, toks, line, out):
        s, sc = self.s, self.sc
        s["verify_ran"] = True
        items = sc.get("verify", [])
        lines = ["[사후 검증 - 상태값 기준]"]
        all_ok = True
        for it in items:
            ok = self._cond(it.get("when"))
            all_ok = all_ok and ok
            lines.append(f"  {'✔' if ok else '✘'} {it['label']}")
        missing_post = [t for t in sc.get("post_checks", []) if t not in s["fresh"]]
        if missing_post:
            lines.append("")
            lines.append("사후 확인 미수행 (마지막 변경 이후 다시 조회하지 않음): " +
                         ", ".join(self._check_label(t) for t in missing_post))
            lines.append("→ 조치 후 해당 항목을 다시 확인해야 '복구 완료'로 인정됩니다. 명령 성공만으로 완료 처리하지 않습니다.")
        if all_ok and not missing_post:
            s["verified_ok"] = True
            s["resolved"] = True
            lines.append("")
            lines.append("검증 통과: 복구가 확인되었습니다. `lab finish` 로 평가를 확인하세요.")
        else:
            s["verified_ok"] = False
            lines.append("")
            lines.append("복구 미완료: 위 ✘ 항목의 원인을 추가 진단하세요. (`status`, `hint`)")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _explain(self, toks, line, out):
        if self.s["status"] == "active" and not self.s["explained"]:
            self.s["explained"] = True
            pre = "※ 종료 전 해설 열람: -10점이 적용됩니다.\n"
        else:
            pre = ""
        sc = self.sc
        lines = [pre + f"[정답 및 해설] {sc['title']}", sc.get("explain", "(해설 없음)"), "", "[원인 해설]"]
        for c in sc.get("causes", []):
            tag = "정답" if c.get("correct") else ("타당한 가능성" if c.get("plausible") else "오답")
            lines.append(f"  ({tag}) {c['label']} - {c.get('why', '')}")
        lines += ["", "[권장 진행 순서]"] + [f"  {i + 1}. {w}" for i, w in enumerate(sc.get("walkthrough", []))]
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    # ------------------------------------------------------------ lab commands
    def _lab(self, toks, line, out):
        sub = toks[1].lower() if len(toks) > 1 else "help"
        if sub == "list":
            return self._lab_list(toks, line, out)
        if sub == "history":
            h = self.history()
            lines = ["[훈련 기록 - 가상 실습]"] + [
                f"  {r['time']}  Lab {r['lab']} [{r['lab_id']}] {r['title']}  → {r['result']}  ({r['score']}점)" for r in h[-20:]]
            if not h:
                lines.append("  (기록 없음)")
            return self._emit_to(out, cmd=line, out="\n".join(lines))
        if sub == "start":
            if len(toks) < 3:
                return self._emit_to(out, cmd=line, ok=False, out="사용법: lab start <번호|ID>  예) lab start 1")
            sc, err = self.lab_start(toks[2])
            if err:
                return self._emit_to(out, cmd=line, ok=False, out=err)
            out.clear()
            self._pending_not_in_transcript = False
            try:
                pass
            finally:
                self._pending_not_in_transcript = True
            return
        if sub == "free":
            return self._lab_free(toks, line, out)
        if sub == "help":
            return self._emit_to(out, cmd=line, out=self._help())
        if self.s is None:
            return self._emit_to(out, cmd=line, ok=False, out="활성 실습이 없습니다. `lab start <번호>`")
        if sub == "reset":
            key = self.s["lab_id"]
            spec = self.s.get("free_spec")
            had = self.s["status"] == "active" and (self.s["n_cmds"] > 0 or self.s["actions_log"])
            if had:
                self._abort_record("중단(재시작)")
            sc = self.sc
            self.s = self._new_session(sc)
            self._bind()
            self._emit(kind="sys", out="실습을 처음 상태로 초기화했습니다. (기록 안의 이전 시도는 '중단'으로 보관)\n" + self._banner())
            out.clear()
            return
        if sub == "status":
            return self._status(toks, line, out)
        if sub == "stop":
            if self.s["status"] != "active":
                return self._emit_to(out, cmd=line, ok=False, out="이미 종료된 실습입니다.")
            self._finish(final=False, label="중단(사용자)")
            return self._emit_to(out, cmd=line, out="실습을 중단했습니다. 훈련 기록에 '중단'으로 저장되었습니다.\n해설은 `explain` 으로 볼 수 있습니다.")
        if sub == "finish":
            if self.s["status"] != "active":
                return self._emit_to(out, cmd=line, ok=False, out="이미 종료된 실습입니다.")
            self._finish(final=True)
            return self._emit_to(out, cmd=line, out=self.evaluation_text())
        return self._emit_to(out, cmd=line, ok=False, out=f"알 수 없는 lab 하위 명령: {sub} (`help` 참고)")

    def _lab_list(self, toks, line, out):
        dom = toks[2].lower() if len(toks) > 2 else None
        done = {r["lab_id"] for r in self.history() if r.get("completed")}
        lines = ["[실습 목록]   시작: lab start <번호>", f"{'번호':<4}{'ID':<5}{'난이도':<5}{'시간':<6}{'완료':<4} 제목"]
        for sc in loader.all_scenarios():
            if dom and sc["domain"] != dom:
                continue
            lines.append(f"{sc['lab']:<4}{sc['id']:<5}{sc['difficulty']:<5}{str(sc['minutes']) + '분':<6}{'✔' if sc['id'] in done else '-':<4} {sc['title']}")
        return self._emit_to(out, cmd=line, out="\n".join(lines))

    def _lab_free(self, toks, line, out):
        ids, healthy, sev, sets = [], [], "mid", {}
        i = 2
        if len(toks) < 3:
            return self._emit_to(out, cmd=line, ok=False,
                                 out="사용법: lab free C1,C5 [sev=high] [set 경로=값 ...]\n       lab free healthy:ontap,C1 (정상 장비 + 장애 조합)")
        while i < len(toks):
            t = toks[i]
            if t.lower() == "set":
                for kv in toks[i + 1:]:
                    if "=" in kv:
                        k, v = kv.split("=", 1)
                        sets[k] = True if v.lower() == "true" else False if v.lower() == "false" else int(v) if v.lstrip("-").isdigit() else v
                break
            if t.lower().startswith("sev="):
                sev = t.split("=", 1)[1].lower()
            else:
                for part in t.split(","):
                    part = part.strip()
                    if part.lower().startswith("healthy:"):
                        healthy.append(part.split(":", 1)[1].lower())
                    elif part:
                        sc = loader.find_scenario(part)
                        if sc is None:
                            return self._emit_to(out, cmd=line, ok=False, out=f"알 수 없는 시나리오: {part}")
                        ids.append(sc["id"])
            i += 1
        bad = [h for h in healthy if h not in loader.EVENT_KEY]
        if bad or sev not in ("low", "mid", "high") or not (ids or healthy):
            return self._emit_to(out, cmd=line, ok=False, out="입력 오류: 분야는 synology/nutanix/ontap/lenovo, sev 는 low/mid/high")
        sc = loader.build_free(ids, healthy, sev, sets)
        self._begin(sc)
        out.clear()
        return

    # ------------------------------------------------------------ scoring / finish
    def _frac(self, cat):
        req = [t for t, c in self.sc["checks"].items() if c.get("req") and c.get("cat") == cat]
        if not req:
            return None
        return sum(1 for t in req if t in self.s["collected"]) / len(req)

    def score_items(self):
        s, sc = self.s, self.sc
        items = []

        def add(name, mx, frac, note):
            frac = 1.0 if frac is None else max(0.0, min(1.0, frac))
            items.append({"name": name, "max": mx, "got": round(mx * frac, 1), "note": note})

        f = self._frac("general"); add("초기 상황 파악", 8, f, "필수 일반 점검" if f is not None else "해당 없음(만점)")
        f = self._frac("scope"); add("장애 범위 확인", 8, f, "범위/원인 구분 점검" if f is not None else "해당 없음(만점)")
        add("명령어 선택의 적절성", 8, 1 - s["invalid_cmds"] / 6, f"오류/미지원 명령 {s['invalid_cmds']}회")
        correct = [c["id"] for c in sc["causes"] if c.get("correct")]
        if correct:
            wrong = [d for d in s["diagnoses"] if d not in correct and not next((c for c in sc["causes"] if c["id"] == d), {}).get("plausible")]
            hit = [d for d in s["diagnoses"] if d in correct]
            add("출력 결과 해석", 8, (len(hit) - len(wrong)) / len(correct), f"정답 {len(hit)}/{len(correct)}, 오답 {len(wrong)}")
        else:
            add("출력 결과 해석", 8, None, "해당 없음(만점)")
        f = self._frac("impact"); add("서비스 영향 확인", 8, f, "영향 범위 점검" if f is not None else "해당 없음(만점)")
        f = self._frac("protect"); add("데이터 보호 상태 확인", 8, f, "데이터 보호/이중화 점검" if f is not None else "해당 없음(만점)")
        risky = [a for a in s["actions_log"] if a["risk"] in ("medium", "high", "critical") and a["outcome"] not in ("blocked_approval",)]
        if risky:
            nomiss = sum(1 for a in risky if not a["missing"]) / len(risky)
            rev = sum(1 for a in risky if a.get("reviewed")) / len(risky)
            add("조치 전 위험 검토", 8, 0.6 * nomiss + 0.4 * rev, f"위험 조치 {len(risky)}건 중 선행점검 누락 {sum(1 for a in risky if a['missing'])}건")
        else:
            add("조치 전 위험 검토", 8, None, "위험 조치 없음(만점)")
        needs = any(a.get("approval") for a in sc["actions"])
        if needs and any(a["id"] for a in s["actions_log"]):
            add("작업 승인 확인", 8, 1 - min(1, s["approval_violations"] / 2), f"승인 없이 시도 {s['approval_violations']}회")
        else:
            add("작업 승인 확인", 8, None, "해당 없음(만점)")
        pen = sum(a["penalty"] for a in s["actions_log"])
        f = max(0, 1 - pen / 40)
        if not s["resolved"] and not (sc.get("escalate_expected") and s["escalated"]):
            f *= 0.5
        add("복구 절차 선택", 10, f, f"조치 감점 합계 {pen}")
        if s["verified_ok"]:
            add("사후 검증", 14, 1, "검증 통과")
        elif s["verify_ran"]:
            add("사후 검증", 14, 0.35, "검증 실행했으나 미통과")
        else:
            add("사후 검증", 14, 0, "검증 미실행 (조치 성공 ≠ 복구 완료)")
        ev = (0.5 if s["compared"] else 0) + (0.5 if (s["notes"] or s["evidence_viewed"]) else 0)
        add("증적 수집", 6, ev, "compare/note 사용 여부")
        if sc.get("escalate_expected"):
            add("중단·에스컬레이션 판단", 6, 1 if s["escalated"] else 0, "에스컬레이션 필요 상황")
        else:
            add("중단·에스컬레이션 판단", 6, 0.5 if s["escalated"] else 1, "자체 조치 가능 범위" + (" (불필요한 에스컬레이션)" if s["escalated"] else ""))
        return items

    def _finish(self, final=True, label=None):
        s, sc = self.s, self.sc
        items = self.score_items()
        total = sum(i["got"] for i in items) - min(10, 2 * s["hints_used"]) - (10 if s["explained"] else 0)
        total = int(max(0, min(100, round(total))))
        if label:
            result = label
        elif s["resolved"] and s["verified_ok"]:
            result = "복구 완료(검증됨)"
        elif sc.get("escalate_expected") and s["escalated"]:
            result = "에스컬레이션 종료(미복구)"
        else:
            result = "미해결 종료"
        completed = bool(final and s["resolved"] and s["verified_ok"])
        s["score"], s["result"], s["items"] = total, result, items
        s["status"] = "finished" if final else "stopped"
        self._push_history({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "lab": s["lab"], "lab_id": s["lab_id"],
                            "title": s["title"], "domain": s["domain"], "result": result, "score": total,
                            "completed": completed, "items": items, "notes": s["notes"], "hints": s["hints_used"],
                            "virtual_combo": bool(sc.get("virtual_combo"))})

    def evaluation_text(self):
        s, sc = self.s, self.sc
        items = s.get("items") or self.score_items()
        pen_h = min(10, 2 * s["hints_used"]); pen_e = 10 if s["explained"] else 0
        lines = [f"===== 실습 종료: [{s['lab_id']}] {s['title']} =====", f"최종 결과: {s['result']}   점수: {s['score']}/100 (가상 훈련 점수)",
                 "", "[평가 항목]"]
        for i in items:
            lines.append(f"  {i['name']:<18} {i['got']:>4}/{i['max']:<3} - {i['note']}")
        if pen_h or pen_e:
            lines.append(f"  (감점) 힌트 {s['hints_used']}회 -{pen_h}, 종료 전 해설 열람 -{pen_e}")
        good = [i["name"] for i in items if i["got"] >= 0.8 * i["max"]]
        miss = [i["name"] for i in items if i["got"] < 0.6 * i["max"]]
        lines += ["", "잘한 점: " + (", ".join(good) or "-"), "놓친 항목: " + (", ".join(miss) or "-")]
        risky = [a for a in s["actions_log"] if a["penalty"] > 0]
        lines.append("위험했던 선택: " + (", ".join(f"{a['id']}({a['outcome']}, -{a['penalty']})" for a in risky) or "-"))
        if not s["resolved"]:
            failed = [v["label"] for v in sc.get("verify", []) if not self._cond(v.get("when"))]
            lines.append("복구 실패 원인(미충족 검증 항목): " + (", ".join(failed) or "사후 확인 미수행"))
        else:
            lines.append("복구 실패 원인: 없음 (검증 통과)")
        weak = sorted(items, key=lambda i: i["got"] / i["max"])[:2]
        lines.append("다시 연습할 단계: " + ", ".join(w["name"] for w in weak))
        lines += ["", "[실제 현장에서 별도로 확인할 내용]",
                  "  - 공식 제조사 문서/권고로 모델·버전별 절차와 명령 옵션 재확인",
                  "  - 변경 승인, 작업 창, 롤백 계획, 백업/스냅샷 확인",
                  "  - 시뮬레이션 점수는 실무 숙련도를 확정하지 않습니다.", "", "`explain` 으로 정답 해설, `lab start <번호>` 로 다음 실습을 시작하세요."]
        return "\n".join(lines)

    # ------------------------------------------------------------ export
    def export_markdown(self):
        s, sc = self.s, self.sc
        if not s:
            return ""
        L = ["# 작업 증적 (SIMULATION / 가상 데이터)", "",
             f"- 실습: Lab {s['lab']} [{s['lab_id']}] {s['title']}", f"- 시작: {s['started']}",
             f"- 상태: {s['status']} / 결과: {s['result'] or '진행 중'} / 점수: {s['score'] if s['score'] is not None else '-'}",
             "- 모든 장비·IP·시리얼·출력은 가상 데이터이며 실제 장비와 무관합니다.", "", "## 실행한 가상 명령"]
        L += [f"- `{c['cmd']}` {'OK' if c['ok'] else '오류/미지원'} (tick {c['tick']})" for c in s["cmd_log"]] or ["- (없음)"]
        L += ["", "## 작업 메모"] + ([f"- {n}" for n in s["notes"]] or ["- (없음)"])
        L += ["", "## 판단한 원인", ", ".join(s["diagnoses"]) or "(미제출)", "", "## 선택한 조치"]
        L += [f"- {a['id']} → {a['outcome']} (감점 {a['penalty']})" for a in s["actions_log"]] or ["- (없음)"]
        a, b = flatten(s["initial"]), flatten(s["state"])
        diffs = [f"| {k} | {a.get(k, '')} | {b.get(k, '')} |" for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
        L += ["", "## 작업 전후 상태 비교", "| 항목 | 작업 전 | 작업 후 |", "|---|---|---|"] + (diffs or ["| (변경 없음) | | |"])
        L += ["", f"## 에스컬레이션: {'있음' if s['escalated'] else '없음'}",
              f"## 최종 검증: {'통과' if s['verified_ok'] else ('미통과' if s['verify_ran'] else '미실행')}"]
        return "\n".join(L)

    def export_csv(self):
        s = self.s
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["구분", "내용", "결과", "비고"])
        if not s:
            return buf.getvalue()
        w.writerow(["표시", f"Lab {s['lab']} {s['title']}", "", "SIMULATION / 가상 데이터"])
        for c in s["cmd_log"]:
            w.writerow(["명령", c["cmd"], "OK" if c["ok"] else "오류/미지원", f"tick {c['tick']}"])
        for n in s["notes"]:
            w.writerow(["메모", n, "", ""])
        for d in s["diagnoses"]:
            w.writerow(["진단", d, "", ""])
        for a in s["actions_log"]:
            w.writerow(["조치", a["id"], a["outcome"], f"감점 {a['penalty']}"])
        w.writerow(["에스컬레이션", "있음" if s["escalated"] else "없음", "", ""])
        w.writerow(["최종검증", "통과" if s["verified_ok"] else "미통과/미실행", "", ""])
        return buf.getvalue()
