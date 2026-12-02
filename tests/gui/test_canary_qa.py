"""Independent stdlib scanner controls; no native helper import."""
import ast
import io
import pathlib
import tempfile
import unittest
from unittest.mock import patch
from canary_native import scan_stream, scan_files

BASE = pathlib.Path(__file__).parent

class QAControls(unittest.TestCase):
    def test_utf8_every_boundary(self):
        marker = 'контроль-密碼'.encode('utf-8')
        for chunk in range(1, len(marker) + 2):
            self.assertEqual(scan_stream(io.BytesIO(b'x' + marker + b'y'), (marker,), 100, chunk)[:2], (True, True))
        self.assertEqual(scan_stream(io.BytesIO(b'abc'), (b'z',), 3)[:2], (True, False))
        self.assertFalse(scan_stream(io.BytesIO(b''), (), 3)[0])
        self.assertFalse(scan_stream(io.BytesIO(b'a'), (b'z',), 3, deadline=0)[0])

    def test_missing_read_error_and_hardlink(self):
        marker = (b'fixed-unit-control',)
        with tempfile.TemporaryDirectory(dir=BASE) as root:
            path = pathlib.Path(root) / 'browser-vault.v1'
            self.assertFalse(scan_files(path, marker)['files_complete'])
            path.write_bytes(b'ciphertext-control')
            with patch('canary_native.os.open', side_effect=PermissionError):
                self.assertFalse(scan_files(root, marker)['files_complete'])
            import os
            os.link(path, pathlib.Path(root) / 'hardlink')
            self.assertFalse(scan_files(root, marker)['files_complete'])

    def test_no_vault_cannot_satisfy_all_checks(self):
        with tempfile.TemporaryDirectory(dir=BASE) as root:
            (pathlib.Path(root) / 'ordinary').write_bytes(b'clean')
            self.assertFalse(all(scan_files(root, (b'fixed-unit-control',)).values()))

    def test_ancestor_symlink_escape_is_rejected(self):
        # Known readiness gap: os.open O_NOFOLLOW covers only final component.
        with tempfile.TemporaryDirectory(dir=BASE) as root:
            base = pathlib.Path(root)
            (base / 'outside' / 'child').mkdir(parents=True)
            (base / 'outside' / 'child' / 'browser-vault.v1').write_bytes(b'clean')
            (base / 'alias').symlink_to(base / 'outside', target_is_directory=True)
            self.assertFalse(scan_files(base / 'alias' / 'child', (b'fixed-unit-control',))['files_complete'])

    def test_ast_no_top_level_native_import(self):
        tree = ast.parse((BASE / 'canary_native.py').read_text())
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                self.assertNotEqual(node.module, 'security_native')
        for name in ('canary_native.py', 'site_ipc_native.py', 'test_canary_scan.py'):
            ast.parse((BASE / name).read_text())

if __name__ == '__main__':
    unittest.main()

class StopForScan(unittest.TestCase):
    def test_helper_clears_terminated_process(self):
        from canary_native import stop_for_scan
        class Process:
            done = False
            def poll(self): return 0 if self.done else None
        class Device:
            def __init__(self): self.app = Process()
            def stop_app(self): self.app.done=True; self.app=None
        self.assertTrue(stop_for_scan(Device()))
        class NotStopped(Device):
            def stop_app(self): pass
        self.assertFalse(stop_for_scan(NotStopped()))

class ChromiumIPCMetadata(unittest.TestCase):
    def test_only_known_metadata_is_accepted_without_following_files(self):
        import tempfile,pathlib
        from canary_native import scan_files
        marker=b'synthetic-private-value'
        with tempfile.TemporaryDirectory() as d:
            root=pathlib.Path(d);(root/'browser-vault.v1').write_bytes(b'encrypted-placeholder')
            (root/'SingletonCookie').symlink_to('1234567890')
            r=scan_files(root,(marker,));self.assertTrue(r['files_complete']);self.assertTrue(r['chromium_ipc_links_observed'])
            (root/'1234567890').write_bytes(marker)
            self.assertFalse(scan_files(root,(marker,))['files_complete'])
            (root/'SingletonCookie').unlink();(root/'SingletonCookie').symlink_to('/etc/passwd')
            self.assertFalse(scan_files(root,(marker,))['files_complete'])

class SingletonSocketTarget(unittest.TestCase):
    def test_regular_target_is_rejected_and_dangling_ipc_metadata_has_no_bytes(self):
        import tempfile,pathlib
        from canary_native import scan_files
        marker=b'synthetic-private-value'
        with tempfile.TemporaryDirectory() as d,tempfile.TemporaryDirectory() as target_dir:
            root=pathlib.Path(d);(root/'browser-vault.v1').write_bytes(b'encrypted-placeholder')
            target=pathlib.Path(target_dir)/'SingletonSocket';target.write_bytes(marker)
            (root/'SingletonSocket').symlink_to(target)
            self.assertFalse(scan_files(root,(marker,))['files_complete'])
            target.unlink()
            self.assertTrue(scan_files(root,(marker,))['files_complete'])
