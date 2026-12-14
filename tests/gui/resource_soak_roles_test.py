"""Small local checks for the native soak. No desktop or network needed."""
import json
import os
import time
import unittest
from unittest.mock import Mock
import psutil
from resource_soak_compare import windows
from resource_soak import Sampler, process_role, wake_due


class ProfileTest(unittest.TestCase):
    def test_fixed_labels_only(self):
        process = Mock(pid=20)
        process.cmdline.return_value = ['private-path', '--type=secret', '--type=renderer']
        self.assertEqual(process_role(process, 20, None), 'parent')
        self.assertEqual(process_role(process, 1, {'engine_root': True}), 'cef.engine')
        self.assertEqual(process_role(process, 1, {'engine_root': False}), 'cef.renderer')
        self.assertEqual(process_role(process, 1, None), 'other.renderer')
        process.cmdline.return_value = ['--type=secret']
        process.name.return_value = 'private.exe'
        self.assertEqual(process_role(process, 1, None), 'other.unknown')
        process.cmdline.side_effect = psutil.AccessDenied()
        self.assertEqual(process_role(process, 1, None), 'other.unknown')

    def test_real_sample(self):
        sampler = Sampler(os.getpid(), None, 8192 * 1024**2, profile_roles=True)
        sampler.started = time.monotonic()
        result = json.loads(json.dumps(sampler.sample()))
        self.assertEqual(result['roles']['parent']['private_bytes'], result['parent']['private_bytes'])
        for key in ('private_bytes', 'rss_bytes', 'processes'):
            self.assertEqual(sum(r[key] for r in result['roles'].values()), result['owned'][key])
        sampler.profile_roles = False
        self.assertNotIn('roles', sampler.sample())

    def test_quiet_windows(self):
        samples = []
        for end in (150, 315, 480, 645, 810):
            for dt in (100, 25, 20, 15):
                samples.append(dict(elapsed_seconds=end-dt, native_members_complete=True,
                                    skipped_stale_native_members=0, topology=[0, 2, 2 if dt == 100 else 6]))
        self.assertEqual(len(windows(samples)), 5)
        samples[-1]['native_members_complete'] = False
        with self.assertRaises(AssertionError):
            windows(samples)
        samples[-1]['native_members_complete'] = True
        samples[-4]['topology'][2] = 6
        with self.assertRaises(AssertionError):
            windows(samples)

    def test_schedule(self):
        wakes = []
        for second in range(900):
            if wake_due(second, len(wakes), True):
                wakes.append(second)
        self.assertEqual(wakes, [start + offset for start in (150, 315, 480, 645)
                                 for offset in (0, 8, 16, 24)])
        self.assertFalse(wake_due(2999, 0, False))
        self.assertTrue(wake_due(3000, 0, False))
        self.assertFalse(wake_due(4800, 15, False))


if __name__ == '__main__':
    unittest.main()
