"""Pure stdlib contracts. No native, browser, network or third-party imports."""
import importlib.util
import pathlib
import unittest
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

spec = importlib.util.spec_from_file_location('win_origin_native', pathlib.Path(__file__).with_name('win_origin_native.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class Contracts(unittest.TestCase):
    def report(self, **kw):
        r = dict.fromkeys(m.valid_report.__globals__["KEYS"], False)
        r.update(body_canary=True, executed=True, settled=True)
        r.update(kw)
        return r
    def test_absolute_form(self):
        self.assertEqual(m.canonicalize('http://127.0.0.1:123/report/x?z=%2F'), '/report/x?z=%2F')
        self.assertEqual(m.canonicalize('//a/b'), '//a/b')
    def test_no_bridge_limited_pass(self):
        self.assertTrue(m.verdict(self.report()))
    def test_rejection(self):
        self.assertTrue(m.verdict(self.report(transport=True, rejected=True, authorization_denied=True)))
    def test_generic_rejection_is_inconclusive(self):
        self.assertFalse(m.verdict(self.report(transport=True, rejected=True)))
    def test_acceptance_is_finding_even_without_record(self):
        for seen in (False, True):
            self.assertFalse(m.verdict(self.report(transport=True, accepted=True, synthetic_record_seen=seen)))
    def test_timeout_missing_canary_and_malformed_never_pass(self):
        for r in (self.report(transport=True, settled=False, invoke_timeout=True), self.report(body_canary=False), self.report(executed=1), self.report(accepted=True,rejected=True)):
            self.assertFalse(m.verdict(r))
    def test_page_only_readonly_command_and_embedded_canary(self):
        p = m.page('testnonce','synthetic').decode()
        self.assertIn("invoke('spisok',{})", p)
        self.assertIn('content="testnonce"', p)
        self.assertNotIn('security_password', p)
        self.assertNotIn('location.assign', p)

if __name__ == '__main__':
    unittest.main()
