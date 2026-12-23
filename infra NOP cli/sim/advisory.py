"""Synology 공식 권고(SA-26:14) 기준 버전 비교. 기준 데이터는 data/advisories.json."""
import json
import re
from pathlib import Path

ADV_FILE = Path(__file__).resolve().parent.parent / "data" / "advisories.json"
_VER = re.compile(r"^\d+(?:\.\d+)*(?:-\d+)?$")


def load_advisory():
    return json.loads(ADV_FILE.read_text(encoding="utf-8"))


def parse_ver(v):
    if not isinstance(v, str) or not _VER.match(v.strip()):
        return None
    return tuple(int(x) for x in re.findall(r"\d+", v))


def compare_version(product, installed, adv=None):
    """result: meets|below|missing|not_comparable|no_fix|not_affected|unknown_product"""
    adv = adv or load_advisory()
    entry = next((p for p in adv["products"] if p["product"] == product), None)
    if entry is None:
        return {"result": "unknown_product", "fixed": None,
                "text": "공식 기준 없음 → 자동 안전 판정 불가 (검증 필요)"}
    if entry["status"] == "not_affected":
        return {"result": "not_affected", "fixed": None, "text": "공식: 영향 없음(Not affected)"}
    if entry["status"] == "eol_no_fix":
        return {"result": "no_fix", "fixed": None,
                "text": "공식: 수정 버전 없음(EOL) → 안전 판정 불가, 업그레이드/대체 경로 필요"}
    if installed in (None, "", "-", "?"):
        return {"result": "missing", "fixed": entry["fixed"],
                "text": "설치 버전 정보 누락 → 판정 불가 (수동 확인 필요)"}
    iv, fv = parse_ver(installed), parse_ver(entry["fixed"])
    if iv is None or fv is None:
        return {"result": "not_comparable", "fixed": entry["fixed"],
                "text": "버전 형식이 달라 비교 불가 → 수동 확인 필요 (upstream 버전과 혼용 금지)"}
    if iv >= fv:
        return {"result": "meets", "fixed": entry["fixed"], "text": "수정 기준 충족 (침해 여부와는 별개)"}
    return {"result": "below", "fixed": entry["fixed"], "text": "수정 기준 미달 → 취약 가능, 패치 필요"}


def state_rows(state):
    rows = []
    adv = load_advisory()
    for p in state.get("pkgs", []):
        if p.get("adv"):
            rows.append((p, compare_version(p["adv"], p.get("ver"), adv)))
    return rows


def adv_all(state):
    rows = state_rows(state)
    if not rows:
        return "ok"
    res = [c["result"] for _, c in rows]
    if any(r in ("below", "no_fix") for r in res):
        return "vulnerable"
    if any(r in ("missing", "not_comparable", "unknown_product") for r in res):
        return "unknown"
    return "ok"
