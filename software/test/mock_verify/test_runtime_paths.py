"""Check portable launch paths without opening cameras or serial devices."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from software.test.program_entry.vision_input import VisionInput, VISION_DIR
from software.vision.uav_tracker.app import parse_args


class RuntimePathTests(unittest.TestCase):
    def test_default_model_is_in_repository(self):
        with patch.object(sys, 'argv', ['vision']):
            args = parse_args()
        self.assertEqual(Path(args.model), VISION_DIR / 'models' / 'best.pt')

    def test_child_uses_current_python_and_repository_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            vision = VisionInput(project_dir=tmp)
            with patch('software.test.program_entry.vision_input.subprocess.Popen') as popen, \
                    patch('software.test.program_entry.vision_input.threading.Thread'):
                vision.start()
            args, kwargs = popen.call_args
            self.assertEqual(args[0][0], sys.executable)
            self.assertEqual(args[0][2:4], ['-m', 'software.vision.main'])
            self.assertEqual(Path(kwargs['cwd']), Path(__file__).resolve().parents[3])
            index = args[0].index('--model')
            self.assertEqual(Path(args[0][index + 1]), Path(tmp).resolve() / 'models' / 'best.pt')


if __name__ == '__main__':
    unittest.main()
