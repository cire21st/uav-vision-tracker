"""Headless latency recording: no dashboard, video writer, plotting or shot output."""
import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import math
from pathlib import Path
import sys
import threading
import time
import uuid

from software.test.logger.latency_logger import LatencyLogger


class LatestCamera:
    """Continuously drain the camera; atomically hand inference the newest frame."""
    def __init__(self, camera):
        self.camera = camera
        self.condition = threading.Condition()
        self.stop = threading.Event()
        self.latest = None
        self.sequence = 0
        self.error = None
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        try:
            while not self.stop.is_set():
                begin = time.perf_counter_ns()
                frame = self.camera.read()
                available = time.perf_counter_ns()
                with self.condition:
                    self.sequence += 1
                    self.latest = (frame, self.sequence, begin, available)
                    self.condition.notify_all()
        except Exception as exc:
            self.error = repr(exc)
            self.stop.set()
        finally:
            self.camera.close()
            with self.condition:
                self.condition.notify_all()

    def read(self, previous):
        with self.condition:
            self.condition.wait_for(lambda: self.stop.is_set() or self.sequence != previous)
            if self.error:
                raise RuntimeError(self.error)
            if self.stop.is_set():
                return None
            frame, seq, begin, available = self.latest
            return frame.copy(), seq, begin, available

    def close(self):
        self.stop.set()
        with self.condition:
            self.condition.notify_all()
        self.thread.join(timeout=2)


class TrackingPipeline:
    def __init__(self, source, detector, pick_target, logger, args):
        self.source, self.detector, self.pick_target = source, detector, pick_target
        self.logger, self.args = logger, args
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.latest = None
        self.error = None
        self.session = uuid.uuid4().hex
        self.thread = threading.Thread(target=self.run, daemon=True)

    def run(self):
        previous, locked_id, warmup = 0, None, 0
        try:
            while not self.stop.is_set():
                sample = self.source.read(previous)
                if sample is None:
                    return
                frame, previous, begin, available = sample
                inference_begin = time.perf_counter_ns()
                detections = self.detector.process(frame)
                target = self.pick_target(detections, locked_id)
                height, width = frame.shape[:2]
                if (width, height) != (self.args.width, self.args.height):
                    raise RuntimeError('Actual camera resolution differs from calibration resolution')
                command = 'A,0,0,0'
                if target is not None:
                    locked_id = target.track_id
                    point = target.coordinates(width, height)
                    dx = round(point['cx'] - (width / 2 + self.args.offset_x))
                    dy = round(-(point['cy'] - (height / 2 + self.args.offset_y)))
                    if not (-32768 <= dx <= 32767 and -32768 <= dy <= 32767):
                        raise ValueError('Calibrated coordinate outside int16 range')
                    command = f'A,{dx},{dy},1'
                result_ready = time.perf_counter_ns()
                metadata = dict(session=self.session, frame_id=previous, shared_clock=True,
                    transport='in_process', received_ns=result_ready,
                    timing=dict(capture_begin_ns=begin, frame_available_ns=available,
                                inference_begin_ns=inference_begin, result_ready_ns=result_ready))
                with self.lock:
                    if self.stop.is_set():
                        return
                    metadata['stored_ns'] = time.perf_counter_ns()
                    if warmup < self.args.warmup_frames:
                        warmup += 1
                        self.logger.emit('warmup_vision', **metadata)
                        continue
                    self.logger.emit('vision', **metadata)
                    self.latest = command, metadata
                    self.ready.set()
        except Exception as exc:
            with self.lock:
                self.error = repr(exc)

    def select(self, now_ns):
        with self.lock:
            if self.error:
                raise RuntimeError(self.error)
            if self.source.error:
                raise RuntimeError(self.source.error)
            if self.latest is None:
                return 'I', 'vision_stale', None
            command, metadata = self.latest
            if now_ns - metadata['timing']['frame_available_ns'] > self.args.stale_ms * 1e6:
                return 'I', 'vision_stale', None
            selected = dict(metadata, selected_ns=now_ns)
            return command, 'target_lost' if command == 'A,0,0,0' else 'normal_tracking', selected

    def close(self):
        with self.lock:
            self.stop.set()
        self.source.close()
        self.thread.join(timeout=2)


def response_command(elapsed, args):
    """Rest, small forward pulse, rest, matching reverse pulse; existing M protocol."""
    rest_ns = round(args.rest_seconds * 1e9)
    block_ns = rest_ns + round(args.move_seconds * 1e9)
    leg, phase_ns = divmod(round(elapsed * 1e9), block_ns)
    if phase_ns < rest_ns:
        return 'M,0,0', 'rest', None
    # Inverse of manual.cpp: round(120 * (input / 1200)^3) RPM.
    pulse = round(1200 * (args.move_rpm / 120) ** (1 / 3))
    sign = -1 if args.direction in ('a', 's') else 1
    if leg % 2:
        sign = -sign
    pulse *= sign
    x, y = (pulse, 0) if args.direction in ('a', 'd') else (0, pulse)
    scenario = 'rest_to_motion_forward' if leg % 2 == 0 else 'rest_to_motion_reverse'
    return f'M,{x},{y}', scenario, None


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError('Must be positive and finite')
    return number


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('tracking', 'response'), default='tracking')
    parser.add_argument('--camera', type=int, default=1)
    parser.add_argument('--port', default='COM7')
    parser.add_argument('--vision-dir', type=Path, default=Path(__file__).resolve().parents[3] / 'software' / 'vision')
    parser.add_argument('--csv', type=Path)
    parser.add_argument('--seconds', type=positive, default=60, help='Tracking duration after warmup')
    parser.add_argument('--warmup-frames', type=int, default=5)
    parser.add_argument('--startup-timeout', type=positive, default=60)
    parser.add_argument('--hz', type=positive, default=20)
    parser.add_argument('--stale-ms', type=positive, default=500)
    parser.add_argument('--width', type=int, default=1280)
    parser.add_argument('--height', type=int, default=720)
    parser.add_argument('--backend', choices=('dshow', 'msmf', 'auto'), default='dshow')
    parser.add_argument('--offset-x', type=float, default=101)
    parser.add_argument('--offset-y', type=float, default=134)
    parser.add_argument('--conf', type=float, default=.3)
    parser.add_argument('--device', default='cpu')
    parser.add_argument('--trials', type=int, default=10, help='Response-mode complete forward/reverse cycles')
    parser.add_argument('--rest-seconds', type=positive, default=1.5)
    parser.add_argument('--move-seconds', type=positive, default=.15, help='Duration of each small motion pulse')
    parser.add_argument('--move-rpm', type=positive, default=5, help='Requested motor RPM via existing manual cubic mapping')
    parser.add_argument('--direction', choices=('a', 'd', 'w', 's'), default='d', help='First direction; reverse follows automatically')
    parser.add_argument('--notes', default='')
    args = parser.parse_args()
    if args.warmup_frames < 0 or args.trials < 1 or args.width < 1 or args.height < 1 or args.camera < 0:
        parser.error('Invalid frame count, trial count, resolution or camera index')
    if not 0 <= args.conf <= 1 or not all(math.isfinite(x) for x in (args.offset_x, args.offset_y)):
        parser.error('Invalid confidence or calibration offset')
    if not 5 <= args.hz <= 50:
        parser.error('--hz must be between 5 and 50 (firmware watchdog is 300 ms)')
    if not 1 <= args.move_rpm <= 120:
        parser.error('--move-rpm must be between 1 and 120')
    if args.mode == 'response' and (args.move_seconds < 1 / args.hz or args.rest_seconds < 2 / args.hz):
        parser.error('Motion must span at least one control tick; rest must span at least two')
    return args


def record(args, port, logger, pipeline=None):
    period_ns = round(1e9 / args.hz)
    deadline = time.perf_counter_ns()
    waiting_since = deadline
    started = None
    duration = (args.seconds if args.mode == 'tracking' else
                args.trials * 2 * (args.rest_seconds + args.move_seconds) + args.rest_seconds)
    last_mode = None
    while True:
        now = time.perf_counter_ns()
        if logger.error or logger.metadata.get('rx_error'):
            raise RuntimeError('CSV writer or Serial RX failed; see metadata')
        if logger.last_ack_ns is not None and now - logger.last_ack_ns > 1_000_000_000:
            raise RuntimeError('No command ACK for one second')
        if logger.last_ack_ns is None and now - waiting_since > 1_000_000_000:
            raise RuntimeError('Firmware did not acknowledge control commands')
        if pipeline and pipeline.error:
            raise RuntimeError(pipeline.error)
        ready = pipeline is None or pipeline.ready.is_set()
        if started is None and ready:
            started = now
            logger.emit('measurement_start', pc_ns=now)
        if started is None:
            if now - waiting_since > args.startup_timeout * 1e9:
                raise RuntimeError('Vision warmup/startup timed out')
            command, scenario, metadata = 'I', 'warmup', None
        else:
            elapsed = (now - started) / 1e9
            if elapsed >= duration:
                break
            command, scenario, metadata = (pipeline.select(now) if pipeline else response_command(elapsed, args))
        current_mode = command[0]
        if last_mode is not None and current_mode != last_mode:
            logger.emit('mode_transition', previous=last_mode, current=current_mode)
        last_mode = current_mode
        logger.send(command, scenario, metadata)
        deadline += period_ns
        after = time.perf_counter_ns()
        if after > deadline:
            missed = (after - deadline) // period_ns + 1
            logger.emit('control_overrun', a=missed, b=after - deadline)
            deadline += missed * period_ns  # skip overdue ticks; never burst stale commands
        time.sleep(max(0, (deadline - time.perf_counter_ns()) / 1e9))


def main():
    args = parse_args()
    import serial
    camera = detector = pick_target = None
    configuration = dict(vars(args))
    configuration = {k: str(v) if isinstance(v, Path) else v for k, v in configuration.items()}
    if args.mode == 'response':
        pulse = round(1200 * (args.move_rpm / 120) ** (1 / 3))
        configuration.update(manual_input_magnitude=pulse,
                             nominal_command_rpm=round(120 * (pulse / 1200) ** 3),
                             motion_pattern='rest-forward-rest-reverse; final rest',
                             motion_control='Timed speed pulses; no position return guarantee')
    if args.mode == 'tracking':
        from software.vision.uav_tracker.camera import Camera
        from software.vision.uav_tracker.detector import Detector
        from software.vision.uav_tracker.geometry import pick_target
        model = args.vision_dir / 'models/best.pt'
        # Load before opening the motor port; cold inference is recorded as warmup.
        detector = Detector(str(model), 'track', 'bytetrack.yaml', args.conf, 640, args.device, None)
        configuration['model_sha256'] = hashlib.sha256(model.read_bytes()).hexdigest()
    stamp = datetime.now(timezone(timedelta(hours=9))).strftime('%Y%m%d_%H%M%S')
    path = args.csv or Path(__file__).resolve().parent / '_logs' / stamp / (stamp + '.csv')
    source = pipeline = logger = None
    print(f'Recording only | mode={args.mode} | CSV: {path.resolve()} | Ctrl+C to stop', flush=True)
    with serial.Serial(args.port, 115200, timeout=0, write_timeout=.2) as port:
        try:
            time.sleep(3)
            logger = LatencyLogger(path, port, dict(configuration, controller='record_latency.py',
                vision_dir=str(args.vision_dir.resolve()), control_target_hz=args.hz,
                dashboard=False, video_recording=False, shot_enabled=False,
                pc_receive_definition='In-process result ready; no stdout IPC'))
            port.write(b'I\nL,1\nT,1\n')
            if not logger.ready.wait(3):
                raise RuntimeError('No LAT protocol handshake; upload the measurement uno firmware')
            if args.mode == 'tracking':
                camera = Camera(args.camera, args.backend, args.width, args.height, 30)
                logger.emit('vision_config', config=configuration, shared_clock=True)
                source = LatestCamera(camera)
                pipeline = TrackingPipeline(source, detector, pick_target, logger, args)
                source.thread.start()
                pipeline.thread.start()
            record(args, port, logger, pipeline)
        except KeyboardInterrupt:
            if logger:
                logger.metadata['termination'] = 'keyboard_interrupt'
        except Exception as exc:
            if logger:
                logger.metadata['termination_error'] = repr(exc)
            raise
        finally:
            # Request stop before waiting for camera/inference shutdown.
            try:
                port.write(b'STOP\nI\n')
            except (serial.SerialException, OSError):
                pass
            try:
                if pipeline:
                    pipeline.close()
                    logger.metadata['capture_thread_stopped'] = not source.thread.is_alive()
                    logger.metadata['inference_thread_stopped'] = not pipeline.thread.is_alive()
                elif camera:
                    camera.close()
            finally:
                if logger:
                    try:
                        time.sleep(.2)
                        port.write(b'T,0\nL,0\n')
                    except (serial.SerialException, OSError):
                        pass
                    finally:
                        logger.close()
    print('Recording saved. Run analyze_latency.py separately when needed.')


if __name__ == '__main__':
    main()
