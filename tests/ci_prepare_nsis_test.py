import hashlib,importlib.util,pathlib,subprocess,tempfile,unittest
spec=importlib.util.spec_from_file_location('nsis_ci',pathlib.Path(__file__).resolve().parents[1]/'tools/ci_prepare_nsis.py');ci=importlib.util.module_from_spec(spec);spec.loader.exec_module(ci)
class Integrity(unittest.TestCase):
 def test_partial_or_wrong_bytes_never_pass(self):
  with tempfile.TemporaryDirectory() as d:
   p=pathlib.Path(d)/'asset';p.write_bytes(b'wrong response')
   with self.assertRaises(ValueError):ci.verify(p,ci.NSIS)
 def test_two_attempts_never_execute_or_extract_bad_tool(self):
  with tempfile.TemporaryDirectory() as d:
   calls=[]
   def run(args,**kw):
    calls.append((args,kw));(pathlib.Path(d)/ci.NSIS[2]).write_bytes(b'bad')
   with self.assertRaises(RuntimeError):ci.download(ci.NSIS,pathlib.Path(d),run=run)
   self.assertEqual(len(calls),2);self.assertTrue(all(c[1]['timeout']==60 and c[1]['check'] for c in calls))
 def test_second_verified_download_is_accepted(self):
  payload=b'trusted fixture';asset=('official/repo','tag','asset',hashlib.sha256(payload).hexdigest(),hashlib.sha1(payload).hexdigest(),len(payload))
  with tempfile.TemporaryDirectory() as d:
   calls=[]
   def run(args,**kw):
    calls.append(args);(pathlib.Path(d)/'asset').write_bytes(payload if len(calls)==2 else b'partial')
   self.assertEqual(ci.download(asset,pathlib.Path(d),run=run).read_bytes(),payload)
   self.assertEqual(len(calls),2)
 def test_installer_hooks_configured_and_present(self):
  import json
  root=pathlib.Path(__file__).resolve().parents[1]/'desktop'/'src-tauri'
  conf=json.loads((root/'tauri.conf.json').read_text(encoding='utf-8'))
  rel=conf['bundle']['windows']['nsis']['installerHooks']
  hook=root/rel
  self.assertTrue(hook.is_file(),f'Missing NSIS hooks file: {hook}')
  text=hook.read_text(encoding='utf-8')
  for token in ('NSIS_HOOK_PREINSTALL','NSIS_HOOK_PREUNINSTALL','RmGetList','taskkill.exe'):
   self.assertIn(token,text)
if __name__=='__main__':unittest.main()
