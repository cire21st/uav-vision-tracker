# UAV Vision Tracker

카메라 영상에서 YOLO로 드론을 검출하고 ByteTrack으로 추적한 뒤, 화면 중앙과의 오차를 Arduino에 전달해 2축 Pan/Tilt 모터를 제어하는 프로젝트입니다.

기존 별도 저장소 [uav-tracker-test](https://github.com/cire21st/uav-tracker-test)의 비전 코드·테스트·모델을 **`software/vision/`에 통합**했습니다.

현재 프로젝트는 다음 오류가 있습니다만, 대부분의 로직이 완성되었으므로 해결하지 않았습니다.
- 비전 단독 실행 통신 형식 불일치
- README의 설치, 실행 명령 오래됨
- PC별 환경 재현성 미검증

지연 측정 등의 로그는 no_shot 브랜치를 참고하세요.

## 폴더 구조

```text
uav-vision-tracker/
├── README.md
├── docs/                              공통 설계·회의·과거 연동 문서
│   ├── architecture.md
│   ├── interface.md
│   ├── decisions.md
│   ├── serial-integration-report.md
│   └── proposals/                     이전 펌웨어 변경 참고 코드
├── software/
│   ├── vision/                        YOLO 검출·추적 본체
│   │   ├── README.md
│   │   ├── main.py                    비전 단독 실행 진입점
│   │   ├── requirements.txt
│   │   ├── models/
│   │   │   ├── best.pt                드론 검출 모델
│   │   │   └── README.md              모델 출처·라이선스·체크섬
│   │   ├── uav_tracker/
│   │   │   ├── app.py                 카메라→검출→표시·결과 출력
│   │   │   ├── camera.py              카메라 입력
│   │   │   ├── detector.py            YOLO 검출·추적
│   │   │   ├── geometry.py            중심 좌표·오차 계산
│   │   │   ├── display.py             영상 표시
│   │   │   └── serial_link.py         비전 단독 실행 시 시리얼 전송
│   │   └── tests/                     좌표·시리얼 테스트
│   └── communication/
│       └── servo_controller/          별도 STEP/DIR 제어 예제
├── firmware/
│   ├── arduino/README.md              펌웨어 안내
│   └── motor_control/                 Arduino Uno + MCP2515 CAN 제어
│       ├── README.md
│       ├── platformio.ini             PlatformIO 빌드 설정
│       ├── LATENCY.md                 지연 측정·분석 안내
│       ├── Core/Inc/                  설정·헤더
│       ├── Core/Src/                  C++ 펌웨어
│       ├── Python/                    PC 제어 UI·비전 연결·측정 도구
│       │   └── recordings/            측정 데이터·그래프
│       ├── docs/                      모터 매뉴얼
│       └── legacy/                    이전 시험 코드
├── hardware/
│   ├── bom.md                         부품 목록 초안
│   ├── cad/                           기구 설계 자료 위치
│   └── wiring/                        배선 자료 위치
└── prototypes/                        실험 코드 위치
```

## 비전만 실행하기

Windows, Python 3.11 또는 3.12, USB 카메라가 필요합니다. 저장소 루트의 PowerShell에서:

```powershell
py -3.12 -m venv software/vision/.venv
.\software\vision\.venv\Scripts\python.exe -m pip install -r software/vision/requirements.txt
cd software/vision
.\.venv\Scripts\python.exe main.py --camera 0
```

카메라 영상에 검출 박스·중심점·추적 ID를 표시하고 좌표와 오차를 JSON으로 출력합니다. 아두이노 없이 실행할 수 있습니다. 종료는 `Q` 또는 `Esc`입니다.

기본값은 `models/best.pt`, ByteTrack, 신뢰도 0.50, 1280×720 요청 해상도입니다. 카메라 번호는 환경에 따라 바꿉니다. 클래스는 `0 = quadcopter`, `1 = fixed-wing`입니다. 세부 옵션은 [비전 README](software/vision/README.md)를 참고하세요.

## PC 제어 프로그램과 연결하기

저장소 루트에서 비전 가상환경에 PC 제어용 패키지를 추가합니다.

```powershell
.\software\vision\.venv\Scripts\python.exe -m pip install pygame
pio run -d firmware/motor_control -e uno -t upload
.\software\vision\.venv\Scripts\python.exe firmware/motor_control/Python/control.py --port COM7
```

PlatformIO가 필요하며 `COM7`은 실제 아두이노 포트로 바꿉니다. 제어 창에서 `F1`은 키보드, `F2`는 컨트롤러, `F3`는 비전 모드입니다. 비전 모드의 기본 카메라는 `Python/vision_input.py`의 `VISION_CAMERA`에서 설정합니다(현재 1).

```text
software/vision/main.py
  → YOLO 검출·추적 결과(JSON)
  → firmware/motor_control/Python/vision_input.py
  → control.py → USB 시리얼 → Arduino → CAN → Pan/Tilt 모터
```

`vision_input.py`는 저장소 기준으로 `software/vision/`을 찾습니다. 비전 폴더의 가상환경이 있으면 사용하고, 없으면 제어 프로그램을 실행한 Python을 사용합니다. 이 모드에서는 `control.py`가 COM 포트를 사용하므로 비전을 `--serial` 옵션으로 별도 실행하거나 시리얼 모니터를 함께 열지 않습니다.

비전이 아두이노에 직접 보내는 방식도 지원합니다. 비전 폴더에서 `main.py --serial auto` 또는 `main.py --serial COM7`을 실행합니다. 메시지는 `A,dx,dy,flag\n`이며 오른쪽·위쪽 오차가 양수입니다. 제어 프로그램 경유 방식과 하나를 선택하세요.

## 주요 코드와 문서

| 목적 | 위치 |
| --- | --- |
| YOLO 검출 본체 | `software/vision/uav_tracker/detector.py` |
| 비전 실행 흐름 | `software/vision/uav_tracker/app.py` |
| PC 제어·비전 연결 | `firmware/motor_control/Python/control.py`, `vision_input.py` |
| PC 화면·녹화 도구 | `firmware/motor_control/Python/control_dashboard.py`, `control_overlay*.py` |
| 펌웨어 진입점 | `firmware/motor_control/Core/Src/main.cpp` |
| 자동 추적 제어 | `firmware/motor_control/Core/Src/auto.cpp` |
| 통신·모터·영상 크기 설정 | `firmware/motor_control/Core/Inc/config.h` |
| 펌웨어 빌드·시험 | [motor_control/README.md](firmware/motor_control/README.md) |
| 지연 계측·분석 | [LATENCY.md](firmware/motor_control/LATENCY.md) |

`docs/`의 초기 설계 초안·과거 연동 보고서에는 현재 구현 이전의 내용이 포함되어 있습니다. 현재 실행 방법은 이 문서와 각 모듈 README를 기준으로 확인하세요. CAD·배선 폴더는 현재 안내 문서만 있고, 부품 목록에는 미정 항목이 남아 있습니다.

## 검증

저장소 루트에서:

```powershell
Push-Location software/vision
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Pop-Location
.\software\vision\.venv\Scripts\python.exe -m unittest discover -s firmware/motor_control/Python -p "test_*.py" -v
```

단위 테스트와 빌드는 실제 카메라에서의 탐지 정확도나 하드웨어 추적 성능을 보장하지 않습니다. 실제 장비에서 확인한 결과는 별도로 기록합니다.

## 모델 출처

포함된 `best.pt`는 [TomSmail/drone-yolo-v1](https://huggingface.co/TomSmail/drone-yolo-v1) 커뮤니티 모델이며 CC BY 4.0 라이선스입니다. 출처·파일 크기·SHA-256은 [models/README.md](software/vision/models/README.md)에 기록되어 있습니다.
