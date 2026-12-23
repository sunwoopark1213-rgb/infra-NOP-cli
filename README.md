# 인프라 현장 작업 시뮬레이터

**Streamlit · 4개 장비 분야 · 34개 실습**　·　[상세 설명서](infra%20NOP%20cli/README.md)　·　[실습 폴더](infra%20NOP%20cli/)

가상의 현장에서 **하드웨어 경고와 소프트웨어 장애를 구분하고 복구를 검증**합니다. 작업 전 증거를 남기고, 조치 후 같은 항목을 다시 점검해 무엇이 달라졌는지 설명하는 훈련입니다.

## 빠른 시작

Windows에서 저장소를 내려받고 최상위 폴더에서 PowerShell을 엽니다. Python이 설치되어 있다면 아래 명령을 한 줄씩 실행하세요.

```powershell
cd "infra NOP cli"
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m streamlit run app.py
```

브라우저의 실습 콘솔에서 아래 명령을 입력합니다. 장비, IP, 명령 출력은 모두 가상이며 실제 장비에 연결하지 않습니다.

## 첫 실습 · 점검부터 복구 확인까지

```text
lab list
lab start 1
lab status
commands
```

Lab 1에서는 PHP 패키지 버전을 점검합니다. 화면에 나온 점검 명령을 실행한 뒤 아래 흐름을 따라가세요. 꺾쇠 부분은 해당 실습에서 확인한 ID로 바꿉니다.

| 단계 | 콘솔에서 할 일 |
| --- | --- |
| 관찰 | `evidence`로 점검 결과를 모으고 `note <메모>`로 판단 근거를 남깁니다. |
| 진단 | `diagnose <원인ID>`로 원인을 선택하고 `action list`로 가능한 조치를 확인합니다. |
| 승인과 조치 | `risk <조치ID>`로 영향을 확인하고 승인이 필요하면 `approve` 후 `action run <조치ID>`를 실행합니다. |
| 복구 확인 | 필요하면 `wait` 후 **처음 사용한 점검 명령을 다시 실행**합니다. `compare`로 전후를 비교하고 `verify`로 검증합니다. |
| 마무리 | `lab finish`로 종료하고 `lab history`에서 훈련 기록을 확인합니다. |

> [!WARNING]
> 다른 실습을 시작하면 현재 화면과 메모, 점검 내역이 초기화됩니다. 새 실습으로 넘어가기 전에 필요한 기록을 내보내세요.

## 분야별 실습 선택

| Lab | 분야 | 대표 과제 |
| --- | --- | --- |
| 1–5 | Synology NAS | PHP 버전 판정, 패치 후 앱 장애 |
| 6–12 | Nutanix HCI | CVM 서비스, 노드 응답, 디스크 재구축 |
| 13–19 | NetApp ONTAP | 디스크 소유권, RAID, HA 복구 검증 |
| 20–29 | Lenovo XCC | 전원·팬·메모리 경고, 부품 교체 검증 |
| 30–34 | 복합 장애 | 여러 장비의 증상이 엇갈릴 때 원인 분리 |

<details>
<summary>실습을 마친 뒤 풀이 확인하기</summary>

[실습 정답 가이드](infra%20NOP%20cli/docs/실습_정답_가이드.md)에서 자신의 점검 순서와 조치 근거를 비교하세요. 실습 중에는 `hint`를 쓰면 2점, 종료 전에 `explain`을 쓰면 10점이 차감됩니다.

</details>

---

**실습 시리즈**　 [Nutanix CLI](https://github.com/sunwoopark1213-rgb/nutanix-cli) · [ONTAP CLI](https://github.com/sunwoopark1213-rgb/netapp-cli) · [PHP2Shell](https://github.com/sunwoopark1213-rgb/PHP2shell-cli) · **인프라 현장 작업**
