# UAV Vision Tracker

카메라 영상에서 YOLO로 드론을 검출하고 ByteTrack으로 추적한 뒤, 화면 중앙과의 오차를 Arduino에 전달해 2축 Pan/Tilt 모터를 제어하는 프로젝트입니다.

기존 별도 저장소 [uav-tracker-test](https://github.com/cire21st/uav-tracker-test)의 비전 코드·테스트·모델을 **`software/vision/`에 통합**했습니다. 개발·실행 공통 규칙은 [develop_guide.md](develop_guide.md)를 따릅니다.

## 알려진 제한 사항

- PC별 환경 재현성(새 PC 설치)과 실제 하드웨어 동작은 아직 충분히 검증하지 않았습니다.
- 비전 프로그램(`software.vision.main`)은 단계별 지연 타임스탬프를 출력하지 않습니다. 그래서 `control.py --latency-csv` 측정 결과에는 카메라·추론 구간이 빠지고 PC→모터 구간만 남습니다. 비전 구간까지 측정하려면 `software.test.logger.record_latency`를 사용합니다([측정 안내](software/test/logger/README.md)).

## 폴더 구조

```text
uav-vision-tracker/
├── README.md
├── develop_guide.md                   개발·실행 정책 (경로, 가상환경, PlatformIO)
├── main.py                            최종 시연 진입점 (미정)
├── software/
│   ├── requirements.txt               Python 의존성 (루트 .venv 하나로 통합)
│   ├── vision/                        YOLO 검출·추적 본체
│   │   ├── README.md
│   │   ├── main.py                    비전 단독 실행 진입점 (python -m software.vision.main)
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
│   └── test/                          시스템 통합·검증
│       ├── README.md
│       ├── program_entry/             PC 제어 UI·비전 연결 (control.py, vision_input.py, dashboard, overlay)
│       ├── logger/                    지연 측정·분석 도구와 안내
│       │   └── _logs/                 측정 로그·분석 결과
│       ├── mock_verify/               하드웨어 없이 돌리는 테스트
│       └── legacy/                    이전 그래프·분석 스크립트
├── firmware/
│   └── motor_control/                 Arduino Uno + MCP2515 CAN 제어 (PlatformIO)
│       ├── README.md
│       ├── platformio.ini
│       ├── Core/Inc/                  설정·헤더 (config.h)
│       └── Core/Src/                  C++ 펌웨어
├── hardware/
│   ├── 터렛/                          Pan/Tilt 터렛 부품 STEP·STL·미리보기
│   └── BB탄발사기/                    BB탄 발사기 부품 STL·미리보기
├── _docs/                             설계·회의 자료, 과거 연동 보고서, 모터 매뉴얼
└── _legacy/                           이전 서보·스테퍼 시험 코드 (현재 미사용)
```

## 설치

Windows, Python 3.12, USB 카메라가 필요합니다. **모든 명령은 저장소 루트에서 실행합니다.** `python -m software...` 방식은 루트가 현재 폴더여야 모듈을 찾습니다.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r software/requirements.txt
.\.venv\Scripts\Activate.ps1
```

`software/requirements.txt`에는 비전, PC 제어(pygame), 그래프(matplotlib), PlatformIO가 모두 들어 있습니다. 아래 명령은 가상환경을 활성화했다고 가정합니다. 활성화가 막혀 있으면 `python` 대신 `.\.venv\Scripts\python.exe`, `pio` 대신 `.\.venv\Scripts\pio.exe`를 씁니다.

## 비전만 실행하기

```powershell
python -m software.vision.main --camera 0
```

카메라 영상에 검출 박스·중심점·추적 ID를 표시하고 좌표와 오차를 JSON으로 출력합니다. 아두이노 없이 실행할 수 있습니다. 종료는 `Q` 또는 `Esc`입니다.

기본값은 `software/vision/models/best.pt`, ByteTrack, 신뢰도 0.50, 1280×720 요청 해상도입니다. 카메라 번호는 환경에 따라 바꿉니다. 클래스는 `0 = quadcopter`, `1 = fixed-wing`입니다. 세부 옵션은 [비전 README](software/vision/README.md)를 참고하세요.

## PC 제어 프로그램과 연결하기

```powershell
pio run -d firmware/motor_control -e uno -t upload --upload-port COM7
python -m software.test.program_entry.control --port COM7
```

`COM7`은 실제 아두이노 포트로 바꿉니다. 제어 창에서 `F1`은 키보드, `F2`는 컨트롤러, `F3`는 비전 모드입니다. 비전 모드의 기본 카메라는 `software/test/program_entry/vision_input.py`의 `VISION_CAMERA`에서 설정합니다(현재 1).

```text
software/vision (python -m software.vision.main)
  → YOLO 검출·추적 결과(JSON, 표준 출력)
  → software/test/program_entry/vision_input.py
  → control.py → USB 시리얼 → Arduino → CAN → Pan/Tilt 모터
```

`vision_input.py`는 제어 프로그램을 실행한 Python(`sys.executable`, 즉 루트 `.venv`)으로 비전을 자식 프로세스로 띄웁니다. 이 모드에서는 `control.py`가 COM 포트를 사용하므로 비전을 `--serial` 옵션으로 따로 실행하거나 시리얼 모니터를 함께 열지 않습니다.

비전이 아두이노에 직접 보내는 방식도 지원합니다. `python -m software.vision.main --serial auto` 또는 `--serial COM7`로 실행합니다. 메시지는 매 프레임 `A,dx,dy,flag\n` 텍스트 한 줄이며 오른쪽·위쪽 오차가 양수입니다. 제어 프로그램 경유 방식과 하나만 선택하세요.

## 주요 코드와 문서

| 목적 | 위치 |
| --- | --- |
| YOLO 검출 본체 | `software/vision/uav_tracker/detector.py` |
| 비전 실행 흐름 | `software/vision/uav_tracker/app.py` |
| 비전 → 아두이노 직접 전송 | `software/vision/uav_tracker/serial_link.py` |
| PC 제어·비전 연결 | `software/test/program_entry/control.py`, `vision_input.py` |
| PC 화면·녹화 도구 | `software/test/program_entry/control_dashboard.py`, `control_overlay*.py` |
| 펌웨어 진입점·시리얼 파싱 | `firmware/motor_control/Core/Src/main.cpp` |
| 자동 추적 제어 | `firmware/motor_control/Core/Src/auto.cpp` |
| 통신·모터·영상 크기 설정 | `firmware/motor_control/Core/Inc/config.h` |
| 펌웨어 빌드·시험 | [motor_control/README.md](firmware/motor_control/README.md) |
| 지연 계측·분석 | [software/test/logger/README.md](software/test/logger/README.md) |
| 기구 설계 파일 | `hardware/터렛/`, `hardware/BB탄발사기/` |

`_docs/`의 초기 설계 초안과 과거 연동 보고서에는 지금 구조 이전의 경로(`docs/`, `firmware/arduino/`, `software/communication/` 등)가 남아 있습니다. 현재 실행 방법은 이 문서와 각 모듈 README를 기준으로 확인하세요.

## 검증

```powershell
python -m unittest discover -s software/vision/tests -v
python -m unittest discover -s software/test/mock_verify -v
pio run -d firmware/motor_control -e uno
```

`mock_verify`의 비전 타임스탬프 테스트 1건은 위 제한 사항 때문에 skip됩니다. 단위 테스트와 빌드는 실제 카메라에서의 탐지 정확도나 하드웨어 추적 성능을 보장하지 않습니다. 실제 장비에서 확인한 결과는 `software/test/logger/_logs/`에 기록합니다.

## 모델 출처

포함된 `best.pt`는 [TomSmail/drone-yolo-v1](https://huggingface.co/TomSmail/drone-yolo-v1) 커뮤니티 모델이며 CC BY 4.0 라이선스입니다. 출처·파일 크기·SHA-256은 [models/README.md](software/vision/models/README.md)에 기록되어 있습니다.
