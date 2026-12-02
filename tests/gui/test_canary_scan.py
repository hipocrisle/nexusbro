"""Local stdlib controls; never import browser/native helpers."""
import io
import json
import pathlib
import tempfile
import unittest
from canary_native import scan_stream, scan_files


class ScannerControls(unittest.TestCase):
    def test_split_and_negative(self):
        marker = b'canary-marker-0123456789012345'
        self.assertEqual(scan_stream(io.BytesIO(b'prefix'+marker+b'end'), (marker,), 100, chunk=7)[:2], (True, True))
        self.assertEqual(scan_stream(io.BytesIO(b'clean'), (marker,), 100, chunk=2)[:2], (True, False))

    def test_files_limits_symlink_and_report(self):
        marker = b'canary-marker-0123456789012345'
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'browser-vault.v1'
            path.write_bytes(b'ciphertext')
            result = scan_files(root, (marker,))
            self.assertTrue(all(result[key] for key in ('files_complete', 'files_no_hits', 'vault_file_scanned')))
            self.assertTrue(all(type(v) is bool for v in result.values()))
            self.assertNotIn(marker.decode(), json.dumps(result))
            path.write_bytes(marker)
            self.assertFalse(scan_files(root, (marker,))['files_no_hits'])
            self.assertFalse(scan_files(root, (marker,), file_limit=2)['files_complete'])
            self.assertFalse(scan_files(root, (marker,), total_limit=2)['files_complete'])
            self.assertFalse(scan_files(root, (marker,), count_limit=0)['files_complete'])
            self.assertFalse(scan_files(root, (marker,), seconds=-1)['files_complete'])
            (pathlib.Path(root)/'link').symlink_to('/etc/passwd')
            self.assertFalse(scan_files(root, (marker,))['files_complete'])

    def test_stream_limit_and_empty_root(self):
        self.assertFalse(scan_stream(io.BytesIO(b'123'), (b'12',), 2)[0])
        with tempfile.TemporaryDirectory() as root:
            self.assertFalse(scan_files(root, (b'secret',))['files_complete'])


if __name__ == '__main__':
    unittest.main()
