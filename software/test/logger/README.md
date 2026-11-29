# Latency measurement

## 저장 위치 규칙

기본 로그 위치는 프로젝트 루트 기준 `software/test/logger/_logs/`입니다.
기록 시작 시각(KST)을 `YYYYMMDD_HHMMSS` 형식의 X로 사용합니다.
단일 추출물은 `X.csv`, CSV와 메타데이터 등 복수 추출물은 `X/` 안에 저장합니다.
분석 결과는 `_logs/analysis/X/`로 분리합니다. 종류별 폴더는 만들지 않습니다.
`--csv`, `--latency-csv`, `--output-dir`, `--output`으로 경로를 지정할 때도 이 규칙을 따릅니다.
아래 기존 예시의 `recordings/` 경로는 이 규칙에 맞게 지정해야 합니다.

This measures software intervals, application-level ACK RTT, and RPM feedback
observation. It does **not** measure camera exposure-to-physical-motion E2E.
Missing intervals are never replaced with estimates or zeroes.

## Run

### Headless recorder (recommended for dedicated measurement)

Run with the Vision virtual environment, which already contains the model's
dependencies and pyserial. This script does not import the dashboard, pygame,
Pillow, plotting code, or a video writer. It opens no preview window.

```powershell
.\software\vision\.venv\Scripts\python.exe firmware/motor_control/Python/record_latency.py --camera 1 --port COM7 --seconds 60
```

It runs calibrated AUTO tracking directly and prints its CSV path. Ctrl+C stops
the take and requests motor stop. Use `--csv recordings/headless01.csv` for a
specific new file. The target control rate is 20 Hz on a dedicated main loop;
capture, inference, RX and CSV writing use separate threads. Python/OS timing
is not hard real-time. Overdue ticks are logged and skipped rather than sent
in a burst. A missing LAT handshake or prolonged missing ACK aborts the run.

The first five inference frames are recorded as `warmup_vision`, excluded from
Vision statistics, with IDLE commands during warmup. `measurement_start` marks
the beginning of the requested duration. Warmup command timings remain labeled
`warmup`; they are not silently removed from raw CSV or command statistics.
Set `--warmup-frames 0` to include cold inference deliberately. A 60-second
startup timeout is configurable with `--startup-timeout`.

This is a separate experiment configuration from the dashboard. It does not
record video or request shots. Default calibration is still (+101, +134),
1280x720, CPU, confidence 0.3. Freshness is checked against frame availability,
not result publication. Missing objects retain existing search behavior
(`A,0,0,0`), while stale results send IDLE. Slow inference can therefore cause
IDLE; results are never relabeled fresh to keep the motors running.

For repeatable motor feedback samples without camera/inference:

```powershell
python firmware/motor_control/Python/record_latency.py --mode response --port COM7 --trials 10 --direction d
```

Response mode now performs small reciprocating motion with the existing M
(manual) protocol: rest 1.5 s, forward 5 RPM for 0.15 s, rest 1.5 s, reverse
5 RPM for 0.15 s. `--trials 10` means ten full forward/reverse cycles, followed
by a final rest. `--direction a/d` selects pan and the initial sign; `w/s`
selects tilt. No firmware change is required.

```powershell
python firmware/motor_control/Python/record_latency.py --mode response --port COM7 --trials 10 --move-rpm 5 --move-seconds 0.15
```

The inverse manual cubic mapping converts requested RPM to joystick input;
5 RPM uses magnitude 416. This assumes the current firmware's input limit 1200,
manual limit 120 RPM and deadzone 60. The quantized nominal RPM is stored in
metadata. `--move-rpm` and `--move-seconds` affect response mode only, not AUTO
tracking. Forward and reverse have separate scenario labels.

These are timed speed commands, not a position controller: acceleration, load,
communication timing and gearing affect displacement, and equal pulses do not
guarantee return to the original angle. No measured angle amplitude is claimed.
Small pulses may end before the 100-ms RPM poll observes motion; such trials
can be superseded without a valid response sample. The rest interval is not
proof of stationarity; the firmware baseline qualification still applies.
This test supplies motor feedback response statistics only, not Vision or E2E
measurements. Analyze the CSV separately after recording.

For the original dashboard UI (recommended for existing dashboard users):

```powershell
python firmware/motor_control/Python/control_dashboard.py --port COM7 --latency
```

Upload the `uno` firmware below once before using measurement. `--latency`
saves `latency.csv` and metadata beside the dashboard's existing raw video and
session files, under its timestamped recording directory. The terminal prints
the full CSV path; the dashboard displays `LATENCY REC`. Analyze that CSV with
`analyze_latency.py` below. Alternatively, use `--latency-csv recordings/run01.csv`
to select an explicit filename. Measurement remains OFF without either flag.
Existing calibration, mode controls, shot handling, video and review UI remain
available. `--scenario` and `--notes` also work in the dashboard.

Dashboard capture runs continuously and can overwrite frames before inference.
Capture timestamps and frame IDs are copied atomically with the selected frame.
`Vision processing` includes capture-buffer waiting; `Capture buffer wait` and
`Detection and target selection` show its separate portions. Only frames
consumed by inference contribute Vision samples. The dashboard runs Vision in
the same process, so there is no stdout IPC latency metric. In this path, PC
receive-to-write starts at result readiness, and PC result handling means result
publication rather than JSON parsing. Its model configuration uses confidence
0.3 and calibrated coordinates, unlike the standalone control.py defaults.

From the repository root, close other COM7 users first:

```powershell
pio run -d firmware/motor_control -e uno -t upload
python firmware/motor_control/Python/control.py --port COM7 --latency-csv recordings/run01.csv
python firmware/motor_control/Python/analyze_latency.py recordings/run01.csv
```

The first command uploads firmware. It was built locally; hardware upload and
motor trials are separate from software verification. Install `pyserial`,
`pygame`, and `matplotlib>=3.10` in the controller environment. Vision uses its
existing separate virtual environment. Without `--latency-csv`, normal control
remains the default, and telemetry is not automatically enabled.

Controls remain F1 PC / F2 MANUAL / F3 AUTO. Scenario labels are inferred as
`normal_tracking`, `target_lost`, `vision_stale`, and `mode_transition`.
Use `--scenario rest_to_motion` or another explicit label for an entire take.
This overrides automatic labels, not control behavior. Scenario denotes the PC
request; Arduino status independently reports whether it was applied.

For response trials, select PC mode, send neutral/release all keys, allow at
least 0.5 seconds of stable zero-RPM feedback, then press a direction. Return
to neutral between trials. Repeat for each motor/direction/load. A 0.5-second
wait is a trial procedure, not a measured latency. Continuous AUTO operation
still records software timings, but changing commands can supersede a pending
rest-to-motion trial. Two motors are sent sequentially and analyzed separately.

After pressing ESC, the controller requests IDLE and briefly drains records.
Use a fresh filename for every take. IDs are not reused within a CSV; after
65,535 commands (~54 minutes at 20 Hz), restart the recording. The CSV and its
`.metadata.json` file together define a run. Do not concatenate raw runs.

## Integrated Vision dependency

`vision_input.py` runs this repository's `software/vision/main.py`. The vision
code, model and tests are included; install its dependencies as described in
`software/vision/README.md`. Paths are resolved relative to the repository.
The latency instrumentation from `Python/vision_latency.patch` is already
included in `software/vision/uav_tracker/app.py`; do not reapply the patch.
The controller sets
`UAV_LATENCY=1` only during measurement. The Vision app emits timestamps and
camera/model/runtime configuration. Timing is null when disabled. Model hash,
source hashes, main worktree status, Python/clock identity, reported camera
settings, and package versions are recorded. Reported camera FPS is not an
independent measurement of exposure rate. Record the test load, supply voltage,
gearing, lighting, target motion, and environmental conditions in the run notes.
Pass `--notes "..."` to save these conditions in the metadata file.

## Definitions

All PC timestamps use `perf_counter_ns`; all MCU intervals use unsigned
`micros()` subtraction. `read()` return is frame availability to software,
not sensor exposure. Cross-process PC intervals are enabled only after matching
monotonic clock implementations on Windows Python >=3.10 on both processes.
Unverified environments retain process-local intervals only.

| Metric | End minus start |
| --- | --- |
| Camera read duration | Camera read return minus read entry |
| Vision processing | JSON object/coordinate result ready minus frame available |
| Vision IPC and scheduling | Controller complete-line receipt minus result ready (shared PC clock verified) |
| PC receive-to-write | Serial write entry minus Vision line receipt; includes latest-value wait |
| PC result handling | Result stored minus complete-line receipt (dashboard: result readiness) |
| Controller wait | Result selected minus result stored |
| Serial write API | `write()` return minus entry; not wire completion |
| Command ACK RTT | Complete C-record received on PC minus command write entry |
| Arduino command handler | Handler return minus newline consumed from Serial RX buffer |
| Arduino line-to-CAN call | Per-axis CAN call entry minus newline consumed |
| CAN call duration | `can_send` return minus entry, including its library waits and error diagnostics |
| Command-to-feedback observation | First qualifying RPM RX minus successful CAN call return, same MCU clock |
| Feedback query-to-RX | Qualifying RPM RX minus query call entry |
| Frame available-to-write | Same PC clock, before sending a linked frame command |
| Frame available-to-feedback report | Same PC clock, until the R record reaches the PC; includes reporting queues and serial transport |

These metrics overlap. Do not stack or sum them as E2E; do not sum percentiles.
RTT is not divided by two or labeled serial one-way latency. MCU C-record
receipt includes firmware record queueing and PC receive scheduling.
`Frame available-to-feedback report` is an observed software path, not physical
E2E. A frame reused by multiple commands contributes multiple command-path
observations; Vision processing itself is counted once per session/frame.

## Feedback qualification and limitations

The existing CAN RX parser validates ID, length, checksum and outstanding query.
Only RPM (`0x32`) is used for response qualification; angle (`0x31`) polling is
retained. No new encoder hardware or driver protocol is required.

A response candidate requires a successful zero-target to nonzero-target
transition, a last observed stationary RPM magnitude <=1 within 200 ms, and a
traced command. The first RPM magnitude >=2 qualifies,
provided its query began after that command's CAN call returned. Identical
heartbeats preserve the original sequence and timer. Changed targets cancel
the candidate; failures and a 1-second timeout are separate outcomes. This is
a thresholded rest-to-motion observation, not an acceleration/settling metric.
Direction is not a qualification criterion: driver feedback polarity may differ
from command polarity (the existing plotting tool reflects actual values).
Signed target and actual RPM remain in T/F records for independent checking.

The 25-ms four-slot polling loop gives a nominal 100-ms per-axis RPM interval.
That interval and the driver's unknown sample age are included in the result.
Do not subtract a presumed half-period or claim sub-period onset accuracy.
Last stationary feedback can predate the command by up to 200 ms; disturbance
between polls cannot be excluded. Stable rest between trials is required.

Replies have no transaction ID. Pending queries are not overwritten. A speed
query timeout, failed query transmission, or unmatched/late RPM response marks
that axis unsafe for response measurements for the rest of the session. This
prevents retrying ambiguous queries from silently producing valid-looking
samples. Start a new stable session after investigating the issue. Even in a
clean session, driver sampling behavior is not specified by the RX timestamp.
CAN TX success, CAN ACK, and driver acknowledgements do not prove motion.

## Protocol and raw CSV

`L,1` enables instrumentation (default OFF); `L,0` disables it.
`T,1` enables the existing polling. Traced legacy commands are wrapped as
`L,<seq>,<legacy command>`, e.g. `L,1,A,-100,20,1`. The line fits the existing
31-character payload capacity even with 16-bit sequence and int16 pixel limits.
CAN payloads are unchanged. Legacy unwrapped commands remain supported.

Firmware emits `LAT,<event>,<seq>,<axis>,<a>,<b>,<status>`:

| Event | a | b | status |
| --- | --- | --- | --- |
| H | Protocol version (1) | 0 | 0 |
| C | Command-handler duration, us | 0 | Command status |
| B | Newline-to-CAN call duration, us | 0 | 0 |
| E | CAN call duration, us | 0 | 0 success / 1 failure |
| T | CAN call return timestamp, MCU us | Last RPM RX timestamp, MCU us | Signed target RPM |
| A | Candidate CAN call return, MCU us | Stationary baseline age, us | 0 |
| F | RPM RX timestamp, MCU us | Query-to-RX duration, us | Signed actual RPM |
| R | Response observation interval, us (valid only at status 0) | Query-to-RX duration, us | Response status |
| Q | 0 | 0 | Axis censored (6) |
| D | Number of dropped firmware events | 0 | 0 |

Command statuses: 0 unhandled/invalid, 1 applied, 2 stop pending, 3 idle,
4 arming, 5 duplicate skipped, 6 CAN failure. Response statuses: 0 observed,
2 superseded, 3 CAN failure, 4 response timeout, 5 not eligible,
6 ambiguous query/axis censored. Numeric zero fields of invalid R records are
placeholders and are excluded from statistics. F may have seq=0 when no
candidate is pending; T/F timestamps are raw MCU clock values and must not be
subtracted from PC timestamps. MCU wraparound occurs within long recordings;
firmware intervals already account for it. A reboot requires a new recording.

PC CSV columns are `event,pc_ns,seq,scenario,motor_id,a,b,status,details`.
`details` contains JSON for frame identity and source timestamps. Complete-line
RX has its own thread, rather than 20-Hz GUI polling. A bounded writer queue
keeps disk I/O outside the control loop. Firmware uses a 12-record queue and
only sends when a complete record fits in the UART TX buffer. Dropped records
are counted. End-of-run pending candidates and missing ACKs are reported.

Measurement mode suppresses routine `CAN TX result`, TEL and CANSTAT text to
reduce output contention; RPM raw data is retained in F records. Failure
diagnostics can still block. Polling and logging add overhead, so compare
control-loop behavior with measurement OFF and ON under identical conditions.
Do not claim zero instrumentation overhead or treat the two modes as identical.

## Analysis and PPT artifacts

The analyzer writes `samples.csv`, `summary.csv`, `quality.json`,
`conditions.json`, `stage_latency.png`, `latency_over_time.png`,
`feedback_distribution.png`, and paginated `statistics_*.png` at 200 DPI.
Titles and axes are English. If no response qualifies, the distribution
explicitly says so. No physical E2E graph is invented.

Statistics are grouped by metric, scenario and motor: N, mean, sample standard
deviation (N-1), min, max, P95 and P99. Percentiles use linear interpolation at
`(N-1)*p`. Sample std is N/A for one sample. Keep sample count and repeated-trial
conditions visible, especially for tail percentiles. Quality output includes
missing ACKs, response failures, candidates without an outcome, reused/unused
frames, and logging loss. Check `firmware_handshakes == 1`, writer/RX errors,
drop counts and missing outcomes before presenting results. An old firmware
without LAT support must not be treated as a valid measurement run.

## Software verification

```powershell
python -m unittest discover -s firmware/motor_control/Python -p test_latency.py -v
pio run -d firmware/motor_control -e uno -e vision_tracking_test
```

Tests use synthetic fixtures/fake Serial only; their values are not performance
measurements. Hardware RX validity, actual response timing, and instrumentation
overhead require real trials after uploading the firmware.
