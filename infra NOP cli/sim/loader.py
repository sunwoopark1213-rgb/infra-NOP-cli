"""데이터 파일 로더: 기준 상태(baselines), 명령어 라이브러리(cmdlib), 시나리오(scenarios) 합성."""
import copy
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
SCEN_ORDER = ["synology", "nutanix", "ontap", "lenovo", "integrated"]
DOMAIN_LABEL = {
    "synology": "PHP2Shell 보안 대응", "nutanix": "Nutanix HCI 장애 대응",
    "ontap": "NetApp ONTAP 장애 대응", "lenovo": "Lenovo XCC 하드웨어 장애 대응",
    "integrated": "통합 복합 장애 훈련", "free": "자유 실습",
}
EVENT_KEY = {"synology": "weblog", "nutanix": "alerts", "ontap": "ev", "lenovo": "xev"}
PROMPT = {"synology": "admin@NAS-SIM-001:~$", "nutanix": "nutanix@NTNX-SIM-CVM:~$",
          "ontap": "NET-SIM-001::>", "lenovo": "XCC(LNV-SIM-001)>", "none": "sim>"}

_BUILTIN_LABELS = {"advisory": "공식 수정 기준 비교 (advisory compare)", "ping": "ping 응답 확인"}
_cache = {}


def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def get_path(obj, path, default=None):
    cur = obj
    for p in str(path).split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(p)]
            except (ValueError, IndexError):
                return default
        elif isinstance(cur, dict):
            if p in cur:
                cur = cur[p]
            else:
                return default
        else:
            return default
    return cur


def set_path(obj, path, value):
    parts = str(path).split(".")
    cur = obj
    for i, p in enumerate(parts):
        last = i == len(parts) - 1
        if isinstance(cur, list):
            idx = int(p)
            if last:
                cur[idx] = value
            else:
                cur = cur[idx]
        else:
            if last:
                cur[p] = value
            else:
                if p not in cur or not isinstance(cur[p], (dict, list)):
                    cur[p] = {}
                cur = cur[p]


def deep_merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        elif k == "reach" and isinstance(v, list) and isinstance(base.get(k), list):
            base[k] = base[k] + [copy.deepcopy(x) for x in v if x not in base[k]]   # 여러 분야의 ping 대상을 모두 유지
        else:
            base[k] = copy.deepcopy(v)
    return base


def baseline(domains):
    st = {}
    for d in domains:
        f = DATA / "baselines" / f"{d}.json"
        if f.exists():
            deep_merge(st, load_json(f))
    return st


def cmdlib(domains):
    cmds = {}
    for d in domains:
        f = DATA / "cmdlib" / f"{d}.json"
        if f.exists():
            for spec in load_json(f):
                spec = dict(spec)
                spec["_domain"] = d
                cmds[spec["cmd"].lower()] = spec
    return cmds


_TOK = re.compile(r"@([A-Z]+)")


def subst(obj, vars_):
    """시나리오/조치 안의 '@N' 같은 변수 토큰을 vars_ 값으로 치환 (정의되지 않은 토큰은 그대로 둔다)."""
    if not vars_:
        return obj
    if isinstance(obj, str):
        return _TOK.sub(lambda m: str(vars_[m.group(1)]) if m.group(1) in vars_ else m.group(0), obj)
    if isinstance(obj, list):
        return [subst(x, vars_) for x in obj]
    if isinstance(obj, dict):
        return {(subst(k, vars_) if isinstance(k, str) else k): subst(v, vars_) for k, v in obj.items()}
    return obj


def actionlib(domains):
    lib = {}
    for d in domains:
        f = DATA / "actionlib" / f"{d}.json"
        if f.exists():
            lib.update(load_json(f))
    return lib


def expand_actions(sc):
    """actions 항목의 {"use": "<조치라이브러리ID>"} 를 라이브러리 정의로 펼친다.
    - 같은 키를 쓰면 라이브러리 값을 덮어쓴다 (branches 는 통째로 교체, pre_branches 는 앞에 추가)
    - 항목의 "vars" 는 해당 조치에만 적용되는 변수, 시나리오의 "vars" 는 시나리오 전체에 적용된다.
    """
    doms = sc.get("domains") or ([sc["domain"]] if sc.get("domain") in EVENT_KEY else [])
    lib = actionlib(doms)
    out = []
    for a in sc.get("actions", []):
        if "use" not in a:
            out.append(a)
            continue
        if a["use"] not in lib:
            raise ValueError(f"시나리오 {sc.get('id')}: 조치 라이브러리에 '{a['use']}' 가 없습니다 (분야 {doms})")
        base = copy.deepcopy(lib[a["use"]])
        base["id"] = a.get("id", a["use"])
        pre = a.get("pre_branches", [])
        for k, v in a.items():
            if k in ("use", "vars", "pre_branches", "id"):
                continue
            base[k] = copy.deepcopy(v)
        if pre:
            base["branches"] = copy.deepcopy(pre) + base.get("branches", [])
        out.append(subst(base, a.get("vars")))
    sc["actions"] = out
    return sc


def _raw_index():
    if "raw" in _cache:
        return _cache["raw"]
    raw, order = {}, []
    for dom in SCEN_ORDER:
        f = DATA / "scenarios" / f"{dom}.json"
        if not f.exists():
            continue
        for sc in load_json(f):
            sc["domain"] = dom
            raw[sc["id"]] = sc
            order.append(sc["id"])
    _cache["raw"] = (raw, order)
    return raw, order


def _defaults(sc):
    sc.setdefault("domains", [sc["domain"]] if sc.get("domain") in EVENT_KEY else [])
    for k, d in (("state", {}), ("checks", {}), ("causes", []), ("actions", []), ("timeline", []),
                 ("verify", []), ("post_checks", []), ("on_escalate", []), ("commands", []), ("hints", []),
                 ("walkthrough", []), ("devices", []), ("escalate_expected", False)):
        sc.setdefault(k, copy.deepcopy(d))
    for t in sc.get("post_checks", []):
        sc["checks"].setdefault(t, {})
    labels = dict(_BUILTIN_LABELS)
    for spec in cmdlib(sc["domains"]).values():
        tg = spec.get("tag")
        for t in ([tg] if isinstance(tg, str) else (tg or [])):
            labels.setdefault(t, spec.get("label") or spec.get("desc", t))
    for t, c in sc["checks"].items():
        c.setdefault("label", labels.get(t, t))
    sc.setdefault("difficulty", "중")
    sc.setdefault("minutes", 20)
    sc.setdefault("site", "가상 현장 SIM-SITE-01")
    return sc


def resolve(sc_raw, index, free=False):
    sc = copy.deepcopy(sc_raw)
    comp = sc.get("compose", [])
    if not comp:
        expand_actions(sc)
        sc = subst(sc, sc.get("vars"))
        return _defaults(sc)
    m = {"state": {}, "checks": {}, "causes": [], "actions": [], "timeline": [], "verify": [], "post_checks": [],
         "on_escalate": [], "commands": [], "hints": [], "domains": [], "devices": []}
    esc = False
    for cid in comp:
        b = resolve(index[cid], index)
        m["state"].update(b["state"])
        m["checks"].update(b["checks"])
        for c in b["causes"]:
            c = copy.deepcopy(c); c["id"] = f"{cid}.{c['id']}"; m["causes"].append(c)
        for a in b["actions"]:
            a = copy.deepcopy(a); a["id"] = f"{cid}.{a['id']}"; m["actions"].append(a)
        m["timeline"] += b["timeline"]
        for v in b["verify"]:
            if all(v["label"] != x["label"] for x in m["verify"]):
                m["verify"].append(v)
        for t in b["post_checks"]:
            if t not in m["post_checks"]:
                m["post_checks"].append(t)
        m["on_escalate"] += [dict(r, also=True) for r in b["on_escalate"]]   # 조합 시 구성 시나리오의 규칙을 모두 적용
        m["commands"] += b["commands"]
        m["hints"] += b["hints"]
        for d in b["domains"]:
            if d not in m["domains"]:
                m["domains"].append(d)
        for d in b["devices"]:
            if d not in m["devices"]:
                m["devices"].append(d)
        esc = esc or b.get("escalate_expected", False)
    out = copy.deepcopy(sc_raw)
    out["state"] = {**m["state"], **sc_raw.get("state", {})}
    out["checks"] = {**m["checks"], **sc_raw.get("checks", {})}
    out["causes"] = m["causes"] + sc_raw.get("causes", [])
    out["actions"] = m["actions"] + sc_raw.get("actions", [])
    out["timeline"] = m["timeline"] + sc_raw.get("timeline", [])
    out["verify"] = m["verify"] + sc_raw.get("verify", [])
    out["post_checks"] = m["post_checks"] + [t for t in sc_raw.get("post_checks", []) if t not in m["post_checks"]]
    out["on_escalate"] = sc_raw.get("on_escalate", []) + m["on_escalate"]
    out["commands"] = m["commands"] + sc_raw.get("commands", [])
    out["hints"] = sc_raw.get("hints", []) + m["hints"]
    out["domains"] = sc_raw.get("domains") or m["domains"]
    for d in m["domains"]:
        if d not in out["domains"]:
            out["domains"].append(d)
    out["devices"] = sc_raw.get("devices") or m["devices"]
    out["escalate_expected"] = sc_raw.get("escalate_expected", esc)
    return _defaults(out)


def all_scenarios():
    if "all" in _cache:
        return _cache["all"]
    raw, order = _raw_index()
    res = []
    for n, sid in enumerate(order, 1):
        sc = resolve(raw[sid], raw)
        sc["lab"] = n
        res.append(sc)
    _cache["all"] = res
    return res


def find_scenario(key):
    key = str(key).strip()
    for sc in all_scenarios():
        if key.isdigit() and sc["lab"] == int(key):
            return sc
        if sc["id"].lower() == key.lower():
            return sc
    return None


def healthy_overrides(sc):
    """verify 조건 중 단순 일치(eq) 값을 모아 '정상 상태' 오버라이드로 사용."""
    out = {}
    for v in sc.get("verify", []):
        for k, exp in v.get("when", {}).items():
            if k.startswith("_"):
                continue
            if isinstance(exp, dict):
                if "in" in exp:
                    out[k] = exp["in"][0]
                continue
            out[k] = exp
    return out


def build_free(ids, healthy_domains=(), severity="mid", sets=None):
    raw, _ = _raw_index()
    ids = [i for i in ids if i in raw]
    sets = sets or {}
    sc = {"id": "FREE", "domain": "free", "title": "자유 실습 (가상 훈련용 조합)",
          "difficulty": "사용자 정의", "minutes": 30, "virtual_combo": True,
          "briefing": "자유 실습 모드: 선택한 장애/정상 상태를 조합한 가상 훈련용 상황입니다. "
                      "실제 제품에서 이 조합이 발생 가능한지 검증되지 않았습니다.",
          "compose": ids, "state": {}, "hints": ["자유 실습: `commands` 로 가능한 명령을 확인하세요."],
          "explain": "자유 실습은 정답 해설이 없습니다. 각 장애별 해설은 '훈련 기록 및 복습'에서 확인하세요.",
          "free_spec": {"ids": ids, "healthy": list(healthy_domains), "severity": severity, "sets": sets}}
    warn = []
    try:
        for c in load_json(DATA / "combo_conflicts.json"):
            if set(c["pair"]) <= set(ids):
                warn.append(f"⚠ 모순 조합 주의 ({' + '.join(c['pair'])}): {c['reason']}")
    except (OSError, ValueError):
        pass
    if warn:
        sc["briefing"] += "\n" + "\n".join(warn)
    sc["domains"] = list(dict.fromkeys(list(healthy_domains) + [d for i in ids for d in resolve(raw[i], raw)["domains"]]))
    res = resolve(sc, raw)
    res["domains"] = sc["domains"]
    # 정상 상태 도메인: 베이스라인 그대로(추가 오버라이드 없음)
    for k, v in sets.items():
        res["state"][k] = v
    res["severity"] = severity
    res["devices"] = res.get("devices") or ["(자유 실습 가상 장비)"]
    res["lab"] = "FREE"
    return res
