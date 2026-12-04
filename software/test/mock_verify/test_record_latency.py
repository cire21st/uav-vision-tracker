"""Headless recorder checks; all camera, motor and clock inputs are synthetic."""
import threading
import types
import unittest
from unittest.mock import patch

from software.test.logger.record_latency import TrackingPipeline, record, response_command


class Clock:
    def __init__(self):
        self.ns = 1_000_000_000

    def now(self):
        return self.ns

    def sleep(self, seconds):
        self.ns += round(seconds * 1e9)


class Log:
    def __init__(self, clock=None):
        self.clock = clock
        self.error = None
        self.metadata = {}
        self.last_ack_ns = None
        self.events = []
        self.commands = []

    def emit(self, event, **data):
        self.events.append((event, data))

    def send(self, command, scenario, metadata):
        self.commands.append((self.clock.now(), command, scenario, metadata))
        self.last_ack_ns = self.clock.now()


class HeadlessTests(unittest.TestCase):
    def args(self, **overrides):
        values = dict(hz=20, seconds=.3, mode='response', trials=2, rest_seconds=.1,
                      move_seconds=.05, move_rpm=5, direction='d', startup_timeout=10,
                      warmup_frames=1, width=1280, height=720, offset_x=101,
                      offset_y=134, stale_ms=500)
        values.update(overrides)
        return types.SimpleNamespace(**values)

    def test_response_cycle_starts_neutral_and_has_no_shot(self):
        args = self.args()
        self.assertEqual(response_command(.01, args)[:2], ('M,0,0', 'rest'))
        self.assertEqual(response_command(.11, args)[:2], ('M,416,0', 'rest_to_motion_forward'))
        self.assertEqual(response_command(.16, args)[:2], ('M,0,0', 'rest'))
        self.assertEqual(response_command(.26, args)[:2], ('M,-416,0', 'rest_to_motion_reverse'))
        self.assertEqual(response_command(.31, args)[:2], ('M,0,0', 'rest'))

    def test_response_axis_and_starting_direction(self):
        self.assertEqual(response_command(.11, self.args(direction='a'))[0], 'M,-416,0')
        self.assertEqual(response_command(.26, self.args(direction='a'))[0], 'M,416,0')
        self.assertEqual(response_command(.11, self.args(direction='w'))[0], 'M,0,416')
        self.assertEqual(response_command(.26, self.args(direction='w'))[0], 'M,0,-416')
        self.assertEqual(response_command(.11, self.args(direction='s'))[0], 'M,0,-416')

    def test_control_runs_at_20hz_without_ui_or_bursts(self):
        clock, logger = Clock(), Log()
        logger.clock = clock
        with patch('software.test.logger.record_latency.time.perf_counter_ns', clock.now), patch('software.test.logger.record_latency.time.sleep', clock.sleep):
            record(self.args(), None, logger)
        stamps = [c[0] for c in logger.commands]
        self.assertGreaterEqual(len(stamps), 6)
        self.assertTrue(all(b - a == 50_000_000 for a, b in zip(stamps, stamps[1:])))
        self.assertTrue(all('X' not in c[1] for c in logger.commands))

    def test_writer_failure_aborts_recording(self):
        logger = Log()
        logger.error = 'disk full'
        with self.assertRaisesRegex(RuntimeError, 'writer'):
            record(self.args(), None, logger)
        self.assertEqual(logger.commands, [])

    def test_pipeline_excludes_warmup_and_preserves_calibration(self):
        frame = types.SimpleNamespace(shape=(720, 1280, 3))
        samples = iter([(frame, 1, 10, 20), (frame, 3, 30, 40), None])
        source = types.SimpleNamespace(read=lambda previous: next(samples), error=None)
        target = types.SimpleNamespace(track_id=7, coordinates=lambda w, h: dict(cx=751, cy=484))
        detector = types.SimpleNamespace(process=lambda frame: [target])
        logger = Log()
        pipeline = TrackingPipeline(source, detector, lambda ds, locked: ds[0], logger, self.args())
        pipeline.run()
        self.assertEqual([e[0] for e in logger.events], ['warmup_vision', 'vision'])
        self.assertTrue(pipeline.ready.is_set())
        command, scenario, meta = pipeline.select(50)
        self.assertEqual(command, 'A,10,10,1')
        self.assertEqual(scenario, 'normal_tracking')
        self.assertEqual(meta['frame_id'], 3)
        self.assertEqual(meta['timing']['frame_available_ns'], 40)
        self.assertEqual(pipeline.select(600_000_000)[:2], ('I', 'vision_stale'))


if __name__ == '__main__':
    unittest.main()
