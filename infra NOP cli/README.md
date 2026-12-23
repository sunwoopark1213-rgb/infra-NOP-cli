# 인프라 엔지니어 현장 작업 및 장애 대응 시뮬레이터

가상의 현장에 투입되어 **장비 상태 확인 → 명령 실행 → 원인 분석 → 조치 → 복구 검증**까지 연습하는 Streamlit 실습 프로그램입니다.
Synology NAS(PHP2Shell) · Nutanix HCI · NetApp ONTAP · Lenovo XCC 4개 분야 + 복합 장애, 총 **34개 실습(Lab)**.

> 🔶 **SIMULATION / 가상 데이터** — 모든 장비·IP·시리얼·출력은 가상입니다. 실제 장비에 연결하지 않으며 OS 명령, SSH, 외부 네트워크 접속, 실제 업데이트/교체/재부팅을 수행하지 않습니다.

## 설치 및 실행 (Windows 10/11)
```
pip install streamlit          # 이미 설치돼 있으면 생략
python -m streamlit run app.py # 또는 run.bat 더블클릭
```
브라우저에서 `http://localhost:8501` 로 열립니다. 프로젝트 경로에 한글/공백이 있어도 동작하도록 `pathlib` 와 UTF-8 로 작성했습니다.
필수 파일 누락/JSON 오류/쓰기 권한 문제는 화면에 **한국어 원인과 해결 방법**으로 표시됩니다.

## 실습 진행 방법 (`lab start`)
콘솔 입력창(또는 왼쪽 메뉴의 ▶ 버튼)에서 다음처럼 사용합니다.
```
lab list                 실습 목록 (분야 지정: lab list nutanix)
lab start 1              Lab 1 시작  ← 이전 실습의 상태·화면·점검 기록·메모·승인·조치가 전부 초기화됨
lab start 2              Lab 2 시작  ← Lab 1 기록은 화면에 남지 않음 (진행했다면 '중단' 기록으로만 훈련 기록에 보관)
lab reset                같은 실습을 처음부터 다시
lab status | lab stop | lab finish | lab history
```
실습 중 명령: `commands` `hint`(-2점) `note <메모>` `evidence` `compare`(작업 전/후 비교) `diagnose <원인ID>` `action list` `risk <조치ID>` `approve` `action run <조치ID>` `wait` `verify` `escalate` `explain`(종료 전 -10점) `ping <가상IP>`

권장 순서: 상황 확인 → 점검 명령 → `diagnose` → `risk` → `approve` → `action run` → `wait`(필요 시) → **점검 명령 재실행** → `verify` → `lab finish`.
명령이 성공해도 서비스가 복구된 것이 아닙니다. 조치 후 해당 점검을 다시 하지 않으면 `verify` 가 통과하지 않습니다.

## 메뉴
메인 대시보드 · 1 PHP2Shell · 2 Nutanix · 3 NetApp · 4 Lenovo XCC · 5 통합 복합 장애 · 6 자유 실습(`lab free`) · 7 훈련 기록/복습/내보내기 · 8 시나리오 및 구현 현황

## 시나리오 (34개)
| 분야 | Lab | 내용 |
|---|---|---|
| PHP2Shell | 1–5 (A1–A5) | 취약 버전 확인 · 외부 공개 서비스 · EOL/미확인 버전 · 패치 후 장애 · 침해 의심 |
| Nutanix | 6–12 (B1–B7) | 노드 응답 불가 · CVM 서비스 · 디스크/재구축 · 네트워크 · 서비스 이상 · 유지보수 · 신규 노드 |
| NetApp | 13–19 (C1–C7) | 디스크 장애 · 미할당 · 소유권 충돌 · RAID/aggregate · HA · 교체 후 검증 · 접근 장애 |
| Lenovo | 20–29 (D1–D10) | PSU · 팬 · DIMM · 디스크/RAID · NIC · CPU/보드 · 과열 · 펌웨어 · XCC 접속 불가 · FRU 검증 |
| 복합 | 30–34 (E1–E5) | 노드+네트워크 · 디스크+HA · PSU+Nutanix · PHP 조치 후 앱 장애 · 정보 부족/상충 |

## 정답 가이드
`docs/실습_정답_가이드.md` — 34개 Lab 의 정답 명령·단계·주석, 자유 실습 조합별 정답, 모순 조합 목록 (엔진 재생으로 검증된 경로에서 자동 생성).

## 테스트
```
python tools/run_tests.py     # 단위 테스트 + 34개 시나리오 정답경로/위험경로 검증, 결과를 data/test_status.json 에 기록
python -m unittest discover -s tests -t .
python tests/ui_smoke.py      # streamlit 스텁으로 app.py 전 메뉴/버튼 경로 오류 점검
```
'시나리오 및 구현 현황' 화면은 `test_status.json` 이 없으면 **"테스트 미실행"** 으로 표시합니다(완료로 표시하지 않음).

## 구조
```
app.py                 Streamlit UI
sim/engine.py          공통 시뮬레이션 엔진 (상태·분기·타임라인·승인·위험·검증·평가·저장)
sim/loader.py          데이터 로더 (조치 라이브러리 use, 변수 @N 치환, 합성/자유 실습)
sim/advisory.py        Synology 공식 기준 버전 비교
sim/ui_data.py         UI 데이터 가공/환경 점검
data/baselines/        분야별 정상 상태(가상 자산 상태)
data/cmdlib/           가상 CLI 명령 정의(출력 템플릿, 해석 가이드, 검증 필요 표시)
data/actionlib/        조치 정의(위험도, 승인, 선행 점검, 결과 분기)
data/scenarios/        시나리오(초기 상태 변화, 점검·원인·조치·타임라인·검증·해설)
data/advisories.json   공식 권고문 기준(출처 URL, 마지막 확인일)
data/assets.json       가상 자산 목록
data_store/            진행 상황·훈련 기록(JSON) — 삭제해도 안전
```
**새 장애 추가**: `data/scenarios/*.json` 에 항목을 추가하면 됩니다. 엔진 코드는 수정하지 않습니다. 조치는 `{"use": "<actionlib ID>"}` 로 재사용하고 `vars`(`@N` 등)로 대상 노드/디스크를 지정합니다.

## 공식 자료 및 검증 정책
- Synology 수정 기준: Synology-SA-26:14 (CVE-2026-109618/109619), 마지막 확인 2026-10-27. PHP upstream 버전과 패키지 빌드 번호를 혼용하지 않으며, 기준에 없거나 버전을 알 수 없으면 `검증 필요`로 처리합니다.
- `[모델·버전별 확인 필요]` 표시 명령은 훈련용 가상 명령/출력입니다. `cluster status`·`genesis status`·ONTAP `storage ...`·`event log show` 는 실제 제품 명령 형식이지만 **출력은 가상**이며 버전/플랫폼에 따라 다릅니다.
- 연쇄 효과(전원 복구→CVM 재합류 등)는 **가상 훈련용 규칙**입니다. 혼합 노드(HX3321+HX650 V3 CN) 지원 여부, FRU/펌웨어 호환성, 교체 절차는 확정하지 않으며 공식 문서 확인 대상입니다.
- 시뮬레이션 점수는 실무 숙련도를 확정하지 않습니다.

## 알려진 제한사항
- 개발 환경(Linux 샌드박스)에는 Streamlit 이 없어 **화면 렌더링은 직접 실행해 보지 못했습니다.** 엔진/데이터/UI 로직은 자동 테스트와 스텁 실행으로 검증했습니다. 첫 실행 시 화면 배치 확인이 필요합니다.
- 자유 실습의 장애 조합은 `가상 훈련용 조합`입니다.
