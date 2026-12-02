"""Offline unit checks of actual probe helpers; no native security claim."""
import importlib.util,json,pathlib,tempfile,types,unittest,os
from unittest.mock import patch
p=pathlib.Path(__file__).parent/'gui/site_ipc_native.py'
spec=importlib.util.spec_from_file_location('site_probe',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Contract(unittest.TestCase):
 def test_valid_and_negative_reports(self):
  good=dict.fromkeys(('executed','tauri','internals','ipc','transport','accepted','rejected','settled','console_sent'),False)
  good.update(executed=True,settled=True,console_sent=True);self.assertTrue(m.valid_report(good))
  for key in ('executed','settled','console_sent'):
   bad=dict(good);bad[key]=False;self.assertFalse(m.valid_report(bad))
  for bad in (None,{},dict(good,extra=False),dict(good,executed=1),dict(good,transport=True),dict(good,accepted=True)):
   self.assertFalse(m.valid_report(bad))
 def test_cleanup_attempts_remaining_operations_after_failure(self):
  seen=[]
  def broken():raise OSError('synthetic cleanup failure')
  self.assertTrue(m.cleanup_operations([broken,lambda:seen.append(True)]));self.assertEqual(seen,[True])
  self.assertFalse(m.cleanup_operations([lambda:None]))
 def test_non_ci_refused_and_failure_report_written(self):
  with tempfile.TemporaryDirectory() as d,patch.dict(os.environ,{'GITHUB_ACTIONS':'false'}):
   out=pathlib.Path(d)/'result';self.assertEqual(m.run(types.SimpleNamespace(out=str(out),exe='unused',cef='unused')),1)
   x=json.loads((out/'results.json').read_text());self.assertFalse(x['passed']);self.assertTrue(x['failed']);self.assertTrue(all(type(v)is bool for v in x.values()))
 def test_page_and_iframe_scripts_are_served_not_inspector_injected(self):
  a=m.page('main','synthetic-nonce','synthetic-rule','synthetic-owner');b=m.page('iframe','synthetic-nonce','synthetic-rule','synthetic-owner')
  self.assertIn(b'<iframe',a);self.assertNotIn(b'<iframe',b)
  self.assertIn(b"fetch('/canary/'",a);self.assertIn(b'__NEXUSBRO_COSMETIC__',a)
if __name__=='__main__':unittest.main()
