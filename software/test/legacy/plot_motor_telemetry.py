"""Live 0x32 RPM / 0x31 relative angle plots for the Uno CAN firmware.

Install: python -m pip install pyserial matplotlib
Upload:  pio run -d firmware/motor_control -e uno -t upload
Run:     python firmware/motor_control/Python/plot_motor_telemetry.py --port COM7

Close control.py/dashboard/Serial Monitor first: this process owns the port.
Hold W/A/S/D in the plot window to move; release or press X/space to stop.
Angles are motor-shaft degrees, relative to each motor's first encoder reply.
The target angle integrates commanded RPM, without modelling ACC or gearing.
Actual curves are reflected about the time axis; CSV keeps raw feedback signs.
Click Record to start a CSV, and Stop Recording to save it. Each take is separate.
CSV also includes actual_plot (the reflected value), units and recording time.
Protocol reference: makerbase-motor/MKS-SERVO42D-57D, CAN manual V1.0.6.
"""

import argparse
import csv
import math
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path


class CSVRecorder:
    """Stream only selected recording intervals to distinct CSV files."""

    fields = ('elapsed_ms', 'motor_id', 'command', 'target', 'actual',
              'actual_plot', 'unit', 'record_elapsed_s')

    def __init__(self, directory, preferred_path=None):
        self.directory = Path(directory)
        self.preferred_path = preferred_path
        self.file = None
        self.path = None
        self.rows = 0

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    @property
    def active(self):
        return self.file is not None

    def start(self):
        if self.active:
            return
        base = (Path(self.preferred_path) if self.preferred_path else
                self.directory / (datetime.now(timezone(timedelta(hours=9))).strftime('%Y%m%d_%H%M%S') + '.csv'))
        base.parent.mkdir(parents=True, exist_ok=True)
        candidate = base
        index = 0
        while True:
            try:
                stream = candidate.open('x', newline='', encoding='utf-8-sig')
                break
            except FileExistsError:
                raise FileExistsError(f'Recording already exists: {candidate}')
        try:
            writer = csv.writer(stream)
            writer.writerow(self.fields)
            stream.flush()
        except Exception:
            stream.close()
            raise
        self.file, self.writer = stream, writer
        self.path = candidate.resolve()
        self.rows = 0
        self.started = self.last_flush = time.monotonic()
        print(f'Recording CSV: {self.path}', flush=True)

    def write(self, sample):
        if not self.active:
            return
        ms, motor, command, target, actual = sample
        now = time.monotonic()
        self.writer.writerow((ms, motor, command, target, actual, -actual,
                              'rpm' if command == 0x32 else 'deg',
                              round(now - self.started, 6)))
        self.rows += 1
        if now - self.last_flush >= 1:
            self.file.flush()
            self.last_flush = now

    def close(self):
        if self.active:
            stream, self.file = self.file, None
            stream.close()
            print(f'CSV saved: {self.path} ({self.rows} samples)', flush=True)


def parse_sample(line):
    """Return validated (ms, id, command, target, actual), or None for logs."""
    parts = line.strip().split(',')
    if len(parts) != 6 or parts[0] != 'TEL':
        return None
    try:
        ms, motor, command = map(int, parts[1:4])
        target, actual = map(float, parts[4:])
    except ValueError:
        return None
    if ms < 0 or motor not in (1, 2) or command not in (0x31, 0x32):
        return None
    if not all(math.isfinite(v) for v in (target, actual)):
        return None
    return ms, motor, command, target, actual


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--port', required=True)
    parser.add_argument('--baud', type=int, default=115200)
    parser.add_argument('--window', type=float, default=20, help='Visible seconds')
    parser.add_argument('--can-debug', action='store_true', help='Print per-motor CAN receive diagnostics')
    parser.add_argument('--csv', type=Path, help='Start recording immediately to this CSV path')
    parser.add_argument('--record-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'logger' / '_logs', help='Recording directory (default: software/test/logger/_logs)')
    parser.add_argument('--record-on-start', action='store_true', help='Start recording on launch')
    args = parser.parse_args()
    if not math.isfinite(args.window) or args.window <= 0:
        parser.error('--window must be positive and finite')

    import serial
    import matplotlib
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation
    from matplotlib.widgets import Button

    for setting in matplotlib.rcParams:
        if setting.startswith('keymap.'):
            matplotlib.rcParams[setting] = []
    print(f'Motor telemetry v3 | file: {Path(__file__).resolve()}', flush=True)

    with CSVRecorder(args.record_dir, args.csv) as recorder:
        if args.record_on_start or args.csv:
            recorder.start()
        with serial.Serial(args.port, args.baud, timeout=0, write_timeout=0.2) as port:
            try:
                # Uno resets on port open; allow startup delay + CAN initialization.
                time.sleep(4)
                port.reset_input_buffer()
                port.write(b'I\nT,1\n')
                fig, axes = plt.subplots(2, 2, figsize=(12, 7), sharex=True)
                fig.canvas.manager.set_window_title('Motor telemetry v3 - CSV Record / STOP')
                # Disconnect the toolbar's handler as well as clearing rcParams:
                # some backends/toolbars cache shortcuts when initialized.
                handler = getattr(fig.canvas.manager, 'key_press_handler_id', None)
                if handler is not None:
                    fig.canvas.mpl_disconnect(handler)
                fig.suptitle('Hold W/A/S/D to move | release / X / space: stop\n'
                             'Target angle = integral of commanded RPM (relative motor shaft)')
                series, lines, notices = {}, {}, {}
                capacity = max(100, int(args.window * 30))
                for col, motor in enumerate((1, 2)):
                    for row, command in enumerate((0x32, 0x31)):
                        axis = axes[row, col]
                        unit = 'RPM' if command == 0x32 else 'degrees'
                        axis.set_title(f'Motor {motor}: 0x{command:02X}')
                        axis.set_ylabel(unit)
                        axis.set_xlabel('Board elapsed time (s)')
                        axis.grid(True, alpha=0.3)
                        key = motor, command
                        series[key] = tuple(deque(maxlen=capacity) for _ in range(3))
                        lines[key] = axis.plot([], [], label='Target', linestyle='--')[0], \
                            axis.plot([], [], label='Actual')[0]
                        axis.legend(loc='upper left')
                        notices[key] = axis.text(0.5, 0.5, 'Waiting for motor feedback',
                                                ha='center', transform=axis.transAxes, color='crimson')
                status = fig.text(0.5, 0.01, 'Waiting for CAN replies...', ha='center')
                record_status = fig.text(0.02, 0.025, 'Recording OFF', fontsize=9)
                fig.tight_layout(rect=(0, 0.15, 1, 0.90))
                record_button = Button(fig.add_axes([0.02, 0.065, 0.18, 0.045]),
                                       'Record', color='lightgray')
                stop_button = Button(fig.add_axes([0.82, 0.025, 0.16, 0.045]),
                                     'STOP (X / Space)', color='salmon')
                state = {'key': 'x', 'last_send': 0.0, 'last_reply': None,
                         'ready_at': time.monotonic() + 0.3, 'last_flush': 0.0,
                         'stop_ack': 'not requested', 'stop_pending': False,
                         'stop_sent': -math.inf}
                buffer = bytearray()
                held, blocked = set(), set()

                def refresh_recording():
                    record_button.label.set_text('Stop Recording' if recorder.active else 'Record')
                    record_button.color = 'salmon' if recorder.active else 'lightgray'
                    record_button.ax.set_facecolor(record_button.color)
                    if recorder.active:
                        record_status.set_text(f'REC | {recorder.rows} samples | {recorder.path.name}')
                        record_status.set_color('crimson')
                    elif recorder.path:
                        record_status.set_text(f'Saved {recorder.rows} samples | {recorder.path.name}')
                        record_status.set_color('black')

                def recording_error(exc):
                    try:
                        recorder.close()
                    except OSError:
                        pass
                    refresh_recording()
                    record_status.set_text(f'CSV recording error: {exc}')
                    record_status.set_color('crimson')
                    print(f'CSV recording error: {exc}', flush=True)

                def toggle_recording(_event):
                    try:
                        if recorder.active:
                            recorder.close()
                        else:
                            recorder.start()
                        refresh_recording()
                    except OSError as exc:
                        recording_error(exc)
                    fig.canvas.draw_idle()

                record_button.on_clicked(toggle_recording)
                refresh_recording()

                def send_control():
                    now = time.monotonic()
                    key = state['key'] if now >= state['ready_at'] else 'x'
                    retry_stop = key == 'x' and state['stop_pending'] and now - state['stop_sent'] >= 0.25
                    packet = f'P,{key}\n'.encode('ascii')
                    if retry_stop:
                        packet = b'STOP\nP,x\n'
                    try:
                        port.write(packet)
                        if retry_stop:
                            state['stop_sent'] = now
                        state['last_send'] = now
                    except (serial.SerialException, OSError) as exc:
                        state['key'] = 'x'
                        blocked.update(held)
                        status.set_text(f'Serial error: {exc}')

                def stop():
                    blocked.update(held)
                    state['key'] = 'x'
                    state['stop_ack'] = 'waiting for board ACK'
                    state['stop_pending'] = True
                    state['stop_sent'] = -math.inf
                    print('STOP requested', flush=True)
                    send_control()

                def press(event):
                    key = (event.key or '').lower()
                    if key in ('x', ' ', 'space', 'spacebar', 'escape'):
                        stop()
                    elif key in ('w', 'a', 's', 'd'):
                        repeated = key in held
                        held.add(key)
                        if key not in blocked and not repeated:
                            state['key'] = key
                            send_control()

                def release(event):
                    key = (event.key or '').lower()
                    held.discard(key)
                    blocked.discard(key)
                    if key == state['key']:
                        stop()

                def leave(_event):
                    stop()
                    held.clear()
                    blocked.clear()

                def heartbeat():
                    if time.monotonic() - state['last_send'] >= 0.05:
                        send_control()

                fig.canvas.mpl_connect('key_press_event', press)
                fig.canvas.mpl_connect('key_release_event', release)
                fig.canvas.mpl_connect('figure_leave_event', leave)
                stop_button.on_clicked(lambda _event: stop())
                control_timer = fig.canvas.new_timer(interval=20)
                control_timer.add_callback(heartbeat)
                control_timer.start()

                def update(_frame):
                    now = time.monotonic()
                    try:
                        buffer.extend(port.read(min(port.in_waiting, 8192)))
                        while b'\n' in buffer:
                            raw, _, rest = buffer.partition(b'\n')
                            buffer[:] = rest
                            text = raw.decode('ascii', errors='replace').strip()
                            if text.startswith('ACK,STOP,'):
                                ack = text.split(',', 2)[2]
                                if ack != state['stop_ack']:
                                    print(f'STOP board response: {ack} (CAN transmission result)', flush=True)
                                state['stop_ack'] = ack
                                state['stop_pending'] = ack != 'CAN_TX_OK'
                            if args.can_debug and text.startswith(('CANSTAT,', 'CANRAW,')):
                                print(text, flush=True)
                            sample = parse_sample(text)
                            if sample is None:
                                continue
                            ms, motor, command, target, actual = sample
                            try:
                                recorder.write(sample)
                            except OSError as exc:
                                recording_error(exc)
                            ts, targets, actuals = series[motor, command]
                            seconds = ms / 1000.0
                            if ts and seconds < ts[-1]:
                                # Board reboot/new telemetry session: don't join epochs.
                                for collections in series.values():
                                    for values in collections:
                                        values.clear()
                                stop()
                                state['ready_at'] = now + 0.3
                            if ts and seconds - ts[-1] > 0.3:
                                ts.append(seconds - 0.001)
                                targets.append(math.nan)
                                actuals.append(math.nan)
                            ts.append(seconds)
                            targets.append(target)
                            actuals.append(actual)
                            state['last_reply'] = now
                        if len(buffer) > 8192:
                            buffer.clear()
                    except (serial.SerialException, OSError) as exc:
                        state['key'] = 'x'
                        control_timer.stop()
                        animation.event_source.stop()
                        status.set_text(f'Serial error: {exc}')
                        return

                    latest = max((values[0][-1] for values in series.values() if values[0]), default=0)
                    if recorder.active:
                        refresh_recording()
                    for col, motor in enumerate((1, 2)):
                        for row, command in enumerate((0x32, 0x31)):
                            key = motor, command
                            ts, targets, actuals = series[key]
                            lines[key][0].set_data(list(ts), list(targets))
                            # Reflect Actual about the time axis for display only.
                            lines[key][1].set_data(list(ts), [-value for value in actuals])
                            absent = not ts or latest - ts[-1] > 0.5 or state['last_reply'] is None or now - state['last_reply'] > 0.5
                            notices[key].set_visible(absent)
                            notices[key].set_text(f'No recent CAN feedback: motor {motor}')
                            axis = axes[row, col]
                            axis.set_xlim(max(0, latest - args.window), max(args.window, latest))
                            axis.relim()
                            axis.autoscale_view(scalex=False)
                    missing = [f'M{m}/0x{c:02X}' for (m, c), values in series.items()
                               if not values[0] or latest - values[0][-1] > 0.5]
                    stale = state['last_reply'] is None or now - state['last_reply'] > 0.5
                    status.set_text(('No recent CAN feedback' if stale else 'Receiving') +
                                    f" | command: {state['key']} | STOP: {state['stop_ack']}"
                                    f" | missing: {', '.join(missing) or '-'}")

                animation = FuncAnimation(fig, update, interval=100, cache_frame_data=False)
                plt.show()
            finally:
                if 'control_timer' in locals():
                    control_timer.stop()
                # Firmware also stops motion after its existing 300 ms control timeout.
                if port.is_open:
                    try:
                        port.write(b'STOP\nP,x\nI\nT,0\n')
                        port.flush()
                    except (serial.SerialException, OSError):
                        pass


if __name__ == '__main__':
    main()
