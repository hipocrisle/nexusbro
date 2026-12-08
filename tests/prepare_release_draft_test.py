"""Pure publication contract tests: no GitHub calls, no tags/releases created."""
import pathlib,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
from prepare_release_draft import ensure_draft,validate_resource,validate_paired,optional_api,validate_native_jobs,NATIVE_REQUIRED,validate_runtime_bindings,validate_light_binary,release_gates,release_playback_path,validate_functional_playback
SOURCE='a'*40
class Evidence(unittest.TestCase):
 def test_both_native_inputs_and_short_light_binary_are_bound(self):
  validate_runtime_bindings('123','123','123')
  for linux,windows in [('123','122'),('122','123'),('123',None)]:
   with self.subTest(linux=linux,windows=windows),self.assertRaises(AssertionError):validate_runtime_bindings('123',linux,windows)
  validate_light_binary({'binary_sha256':'b'*64},'b'*64)
  for light in ({},{'binary_sha256':'c'*64}):
   with self.subTest(light=light),self.assertRaises(AssertionError):validate_light_binary(light,'b'*64)

 def test_successful_job_without_new_native_steps_never_accepts(self):
  jobs=[dict(name=name,status='completed',conclusion='success',steps=[dict(name=title,status='completed',conclusion='success') for title in titles]) for name,titles in NATIVE_REQUIRED.items()]
  validate_native_jobs(jobs)
  import copy
  missing=copy.deepcopy(jobs);missing[0]['steps'].pop(2)
  with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(missing)
  skipped=copy.deepcopy(jobs);skipped[0]['steps'][2]['conclusion']='skipped'
  with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(skipped)
 def test_popup_steps_cannot_be_missing_skipped_or_failed_in_release_evidence(self):
  import copy
  from native_release_evidence import PRODUCER_REQUIRED,PRODUCER_JOB_NAMES
  variants=[(False,[(name,titles,'Native Windows original-request popup gate' if name=='runtime' else 'Native Linux original-request popup gate') for name,titles in NATIVE_REQUIRED.items()]),
            (True,[(PRODUCER_JOB_NAMES[p],PRODUCER_REQUIRED[p],'Native original-request popup Window and Tab acceptance') for p in ('windows','linux')])]
  for producer,definitions in variants:
   jobs=[dict(name=name,status='completed',conclusion='success',steps=[dict(name=t,status='completed',conclusion='success') for t in titles],**({'producer_build':True} if producer else {})) for name,titles,_ in definitions]
   validate_native_jobs(jobs,allow_producer=producer)
   for index,(name,titles,popup_title) in enumerate(definitions):
    self.assertIn(popup_title,titles)
    for outcome in ('missing','skipped','failure','in_progress'):
     with self.subTest(producer=producer,job=name,outcome=outcome):
      bad=copy.deepcopy(jobs);steps=bad[index]['steps'];step=next(s for s in steps if s['name']==popup_title)
      if outcome=='missing':steps.remove(step)
      elif outcome=='in_progress':step.update(status='in_progress',conclusion=None)
      else:step['conclusion']=outcome
      with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(bad,allow_producer=producer)
 def test_windows_reuse_requires_actual_whole_super_sleep_and_media(self):
  import copy
  title='Actual whole-Super sleep, guarded media, isolated profiles and wake (Windows reuse)'
  self.assertIn(title,NATIVE_REQUIRED['runtime'])
  jobs=[dict(name=name,status='completed',conclusion='success',steps=[dict(name=t,status='completed',conclusion='success') for t in titles]) for name,titles in NATIVE_REQUIRED.items()]
  validate_native_jobs(jobs)
  for outcome in ('missing','skipped','failure','in_progress'):
   with self.subTest(outcome=outcome):
    bad=copy.deepcopy(jobs);steps=next(j['steps'] for j in bad if j['name']=='runtime');step=next(s for s in steps if s['name']==title)
    if outcome=='missing':steps.remove(step)
    elif outcome=='in_progress':step.update(status='in_progress',conclusion=None)
    else:step['conclusion']=outcome
    with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(bad)
 def test_reuse_custom_chrome_fullscreen_gates_are_mandatory_on_both_platforms(self):
  import copy
  titles={'runtime':'Native Windows custom-timezone quality subtitles and real fullscreen acceptance','Native Linux from existing matching binary':'Native Linux custom-timezone quality subtitles and real fullscreen acceptance'}
  jobs=[dict(name=name,status='completed',conclusion='success',steps=[dict(name=t,status='completed',conclusion='success') for t in required]) for name,required in NATIVE_REQUIRED.items()]
  validate_native_jobs(jobs)
  for name,title in titles.items():
   self.assertIn(title,NATIVE_REQUIRED[name])
   for outcome in ('missing','skipped','failure','in_progress'):
    with self.subTest(job=name,outcome=outcome):
     bad=copy.deepcopy(jobs);steps=next(j['steps'] for j in bad if j['name']==name);step=next(s for s in steps if s['name']==title)
     if outcome=='missing':steps.remove(step)
     elif outcome=='in_progress':step.update(status='in_progress',conclusion=None)
     else:step['conclusion']=outcome
     with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(bad)
 def functional_fixture(self):
  state={'position':0.25,'duration':1343.6,'decoded':10,'dropped':0,'video_width':1280,'video_height':720,'playing':True}
  last={'position':120.6,'duration':1343.6,'decoded':3627,'dropped':0,'video_width':1280,'video_height':720,'playing':True}
  return {'desktop_source':SOURCE,'producer_run':123,'binary_sha256':'b'*64,
   'performance_comparison_accepted':False,'quality_selection':'default_vp9',
   'functional_playback':{'completed':True,'played_media_seconds':120.35,'wall_seconds':134.8,
    'buffer_events':[{'position':15.6,'duration_seconds':3.6,'resumed_without_input':True}],
    'first_state':state,'last_state':last},
   'decode':{'codec':'vp9','decoder':'vpx','platform_decoder':False,'decode_mode':'software','hardware_activity_proven':False,'video_pipelines':1},
   'owned_exit':{k:True for k in ('parent_normal_exit','all_known_native_executions_exited','actual_app_identity_bound','actual_app_execution_exited','launcher_exit_zero')},
   'cleanup_completed':True}
 def test_release_gates_default_is_strict_full(self):
  self.assertEqual(release_gates({}),('full',True,True))
  self.assertEqual(release_gates({'release_policy':{'mode':'functional','performance_claim':False,'memory_process_changed':False}}),('functional',False,False))
  self.assertEqual(release_gates({'release_policy':{'mode':'functional','performance_claim':False,'memory_process_changed':True}}),('functional',False,True))
  self.assertEqual(release_gates({'release_policy':{'mode':'functional','performance_claim':True,'memory_process_changed':False}}),('functional',True,False))
  self.assertEqual(release_gates({'release_policy':{'mode':'full','performance_claim':False,'memory_process_changed':False}}),('full',True,True))
  for bad in ({'release_policy':'functional'},{'release_policy':{'mode':'x','performance_claim':False,'memory_process_changed':False}},{'release_policy':{'mode':'functional','performance_claim':'no','memory_process_changed':False}}):
   with self.subTest(bad=bad),self.assertRaises(AssertionError):release_gates(bad)
 def test_functional_playback_good_payload_passes(self):
  validate_functional_playback(self.functional_fixture(),SOURCE,'123','b'*64)
 def test_functional_playback_refuses_short_or_unbounded(self):
  import copy,math
  good=self.functional_fixture()
  cases=[]
  short=copy.deepcopy(good);short['functional_playback']['played_media_seconds']=119.9;cases.append(short)
  long_wall=copy.deepcopy(good);long_wall['functional_playback']['wall_seconds']=181.5;cases.append(long_wall)
  nan_wall=copy.deepcopy(good);nan_wall['functional_playback']['wall_seconds']=float('nan');cases.append(nan_wall)
  nan_played=copy.deepcopy(good);nan_played['functional_playback']['played_media_seconds']=float('nan');cases.append(nan_played)
  long_stall=copy.deepcopy(good);long_stall['functional_playback']['buffer_events']=[{'position':1,'duration_seconds':20.1,'resumed_without_input':True}];cases.append(long_stall)
  nan_stall=copy.deepcopy(good);nan_stall['functional_playback']['buffer_events']=[{'position':1,'duration_seconds':float('nan'),'resumed_without_input':True}];cases.append(nan_stall)
  no_resume=copy.deepcopy(good);no_resume['functional_playback']['buffer_events']=[{'position':1,'duration_seconds':2,'resumed_without_input':False}];cases.append(no_resume)
  for bad in cases:
   with self.subTest(bad=bad['functional_playback']),self.assertRaises(AssertionError):validate_functional_playback(bad,SOURCE,'123','b'*64)
 def test_functional_playback_refuses_wrong_bindings_and_claims(self):
  import copy
  good=self.functional_fixture()
  cases=[]
  wrong_sha=copy.deepcopy(good);wrong_sha['binary_sha256']='c'*64;cases.append(wrong_sha)
  wrong_source=copy.deepcopy(good);wrong_source['desktop_source']='f'*40;cases.append(wrong_source)
  claimed=copy.deepcopy(good);claimed['performance_comparison_accepted']=True;cases.append(claimed)
  wrong_quality=copy.deepcopy(good);wrong_quality['quality_selection']='av1_manual';cases.append(wrong_quality)
  wrong_decode=copy.deepcopy(good);wrong_decode['decode']['decoder']='dav1d';cases.append(wrong_decode)
  no_exit=copy.deepcopy(good);no_exit['owned_exit']['launcher_exit_zero']=False;cases.append(no_exit)
  dirty=copy.deepcopy(good);dirty['cleanup_completed']=False;cases.append(dirty)
  mismatch=copy.deepcopy(good);mismatch['functional_playback']['played_media_seconds']=125.0;cases.append(mismatch)
  not_playing=copy.deepcopy(good);not_playing['functional_playback']['last_state']['playing']=False;cases.append(not_playing)
  frozen=copy.deepcopy(good);frozen['functional_playback']['last_state']['decoded']=10;cases.append(frozen)
  incomplete=copy.deepcopy(good);incomplete['functional_playback']['completed']=False;cases.append(incomplete)
  for bad in cases:
   with self.subTest(bad=bad),self.assertRaises(AssertionError):validate_functional_playback(bad,SOURCE,'123','b'*64)
 def compatible_fixture(self,video='Qmw2fD-bj1g'):
  geometry={'M7lc1UVf-VE':(1280,720,1343.6),'Qmw2fD-bj1g':(1920,1080,2053.583333)}
  width,height,duration=geometry[video]
  state={'position':0.25,'duration':duration,'decoded':10,'dropped':0,'video_width':width,'video_height':height,'playing':True}
  last={'position':120.6,'duration':duration,'decoded':3627,'dropped':0,'video_width':width,'video_height':height,'playing':True}
  return {'desktop_source':SOURCE,'producer_run':123,'binary_sha256':'b'*64,
   'performance_comparison_accepted':False,'quality_selection':'default_compatible_same_height',
   'video_id':video,'requested_height':height,'automatic_format_attempts':1,'no_owner_intervention':True,
   'functional_playback':{'completed':True,'played_media_seconds':120.35,'wall_seconds':134.8,
    'buffer_events':[{'position':15.6,'duration_seconds':3.6,'resumed_without_input':True}],
    'first_state':state,'last_state':last},
   'decode':{'codec':'av1','decoder':'dav1d','platform_decoder':False,'decode_mode':'software','hardware_activity_proven':False,'video_pipelines':1},
   'owned_exit':{k:True for k in ('parent_normal_exit','all_known_native_executions_exited','actual_app_identity_bound','actual_app_execution_exited','launcher_exit_zero')},
   'cleanup_completed':True}
 def test_release_playback_path_defaults_to_strict_vp9(self):
  self.assertEqual(release_playback_path({}),'default_vp9')
  self.assertEqual(release_playback_path({'release_policy':{'mode':'functional','performance_claim':False,'memory_process_changed':False}}),'default_vp9')
  self.assertEqual(release_playback_path({'release_policy':{'playback_path':'default_vp9'}}),'default_vp9')
  self.assertEqual(release_playback_path({'release_policy':{'playback_path':'default_compatible_same_height'}}),'default_compatible_same_height')
  for bad in ({'release_policy':'x'},{'release_policy':{'playback_path':'av1_manual'}},{'release_policy':{'playback_path':True}}):
   with self.subTest(bad=bad),self.assertRaises(AssertionError):release_playback_path(bad)
 def test_compatible_playback_good_payloads_pass_on_opted_in_policy(self):
  for video in ('Qmw2fD-bj1g','M7lc1UVf-VE'):
   with self.subTest(video=video):
    validate_functional_playback(self.compatible_fixture(video),SOURCE,'123','b'*64,expected_path='default_compatible_same_height')
  zero=self.compatible_fixture();zero['automatic_format_attempts']=0
  validate_functional_playback(zero,SOURCE,'123','b'*64,expected_path='default_compatible_same_height')
  vp9=self.compatible_fixture();vp9['decode'].update(codec='vp9',decoder='vpx')
  validate_functional_playback(vp9,SOURCE,'123','b'*64,expected_path='default_compatible_same_height')
 def test_compatible_playback_refuses_wrong_facts(self):
  import copy
  good=self.compatible_fixture()
  cases=[]
  geometry=copy.deepcopy(good);geometry['functional_playback']['last_state']['video_height']=720;cases.append(geometry)
  width=copy.deepcopy(good);width['functional_playback']['first_state']['video_width']=1280;cases.append(width)
  clip=copy.deepcopy(good);clip['video_id']='dQw4w9WgXcQ';cases.append(clip)
  duration=copy.deepcopy(good)
  for s in ('first_state','last_state'):duration['functional_playback'][s]['duration']=1343.6
  cases.append(duration)
  mismatched=copy.deepcopy(good);mismatched['decode'].update(codec='vp9',decoder='dav1d');cases.append(mismatched)
  mismatched2=copy.deepcopy(good);mismatched2['decode'].update(codec='av1',decoder='vpx');cases.append(mismatched2)
  unknown_codec=copy.deepcopy(good);unknown_codec['decode'].update(codec='h264',decoder='ffmpeg');cases.append(unknown_codec)
  attempts2=copy.deepcopy(good);attempts2['automatic_format_attempts']=2;cases.append(attempts2)
  attempts_bool=copy.deepcopy(good);attempts_bool['automatic_format_attempts']=True;cases.append(attempts_bool)
  attempts_missing=copy.deepcopy(good);del attempts_missing['automatic_format_attempts'];cases.append(attempts_missing)
  manual=copy.deepcopy(good);manual['no_owner_intervention']=False;cases.append(manual)
  lower=copy.deepcopy(good);lower['requested_height']=720;cases.append(lower)
  missing_height=copy.deepcopy(good);del missing_height['requested_height'];cases.append(missing_height)
  wrong_selection=copy.deepcopy(good);wrong_selection['quality_selection']='default_vp9';cases.append(wrong_selection)
  for bad in cases:
   with self.subTest(bad=bad),self.assertRaises(AssertionError):validate_functional_playback(bad,SOURCE,'123','b'*64,expected_path='default_compatible_same_height')
 def test_summary_alone_cannot_elect_the_permissive_mode(self):
  # A compatible summary presented to the default (legacy) validator must be
  # rejected: only the declared policy passes the expected path in.
  compatible=self.compatible_fixture()
  with self.assertRaises(AssertionError):validate_functional_playback(compatible,SOURCE,'123','b'*64)
  with self.assertRaises(AssertionError):validate_functional_playback(compatible,SOURCE,'123','b'*64,expected_path='default_vp9')
  # And the legacy VP9 summary never satisfies an opted-in compatible policy.
  with self.assertRaises(AssertionError):validate_functional_playback(self.functional_fixture(),SOURCE,'123','b'*64,expected_path='default_compatible_same_height')
  # The legacy default call stays byte-identical strict VP9.
  validate_functional_playback(self.functional_fixture(),SOURCE,'123','b'*64)
 def test_verified_producer_output_feeds_validate_native_jobs(self):
  # Cross-module integration: the actual verified_native_jobs output must
  # satisfy the caller for producer, mixed and pure-reuse evidence, while a
  # raw listing can never claim producer evidence.
  import copy
  from native_release_evidence import verified_native_jobs,JOB_NAMES
  from native_release_evidence_test import make_invoke,EVIDENCE,BUILD,SOURCE,CURRENT_RUN
  repo='owner/repo'
  full_reuse={p:[{'id':1000+i,'name':JOB_NAMES[p],'status':'completed','conclusion':'success',
                  'steps':[{'name':t,'status':'completed','conclusion':'success'} for t in NATIVE_REQUIRED[JOB_NAMES[p]]]}]
              for i,p in enumerate(('windows','linux'))}
  producer=verified_native_jobs(repo,BUILD,SOURCE,CURRENT_RUN,{'windows':BUILD,'linux':BUILD},invoke=make_invoke())
  validate_native_jobs(producer,allow_producer=True)
  mixed=verified_native_jobs(repo,BUILD,SOURCE,CURRENT_RUN,{'windows':BUILD,'linux':EVIDENCE['linux']},invoke=make_invoke(jobs=full_reuse))
  validate_native_jobs(mixed,allow_producer=True)
  reuse=verified_native_jobs(repo,BUILD,SOURCE,CURRENT_RUN,dict(EVIDENCE),invoke=make_invoke(jobs=full_reuse))
  validate_native_jobs(reuse)
  validate_native_jobs(reuse,allow_producer=True)
  with self.assertRaisesRegex(AssertionError,'outside the verified path'):validate_native_jobs(producer)
  bad_step=copy.deepcopy(producer)
  bad_step[0]['steps']=[s for s in bad_step[0]['steps'] if s['name']!='Собрать']
  with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(bad_step,allow_producer=True)
  bad_skip=copy.deepcopy(producer)
  bad_skip[1]['steps'][0]['conclusion']='skipped'
  with self.assertRaisesRegex(AssertionError,'Mandatory native check'):validate_native_jobs(bad_skip,allow_producer=True)
  bad_name=copy.deepcopy(producer);bad_name[0]['name']='runtime'
  with self.assertRaisesRegex(AssertionError,'unexpected job name'):validate_native_jobs(bad_name,allow_producer=True)
  bad_flag=copy.deepcopy(producer);bad_flag[0]['producer_build']='yes'
  with self.assertRaisesRegex(AssertionError,'Fresh native job incomplete'):validate_native_jobs(bad_flag,allow_producer=True)
  renamed=copy.deepcopy(producer);renamed[0]['name']='build (windows-latest, x86_64-pc-windows-msvc, nexusbro-windows)-extra'
  with self.assertRaisesRegex(AssertionError,'unexpected job name'):validate_native_jobs(renamed,allow_producer=True)
 def test_missing_or_diagnostic_paired_blocks_release(self):
  good=dict(accepted=True,source=SOURCE,build_run='123',diagnostic_only=False,comparison_valid=True,measurement_valid=True,order=['light','normal','normal','light'],normal_owned_exit_all=True,same_video_quality_decoder=True,raw_report_sha256='d'*64)
  validate_paired(good,SOURCE,'123')
  for value in ({},dict(good,accepted=False),dict(good,diagnostic_only=True),dict(good,source='c'*40),dict(good,order=['light','normal']),dict(good,normal_owned_exit_all=False),dict(good,raw_report_sha256='')):
   with self.subTest(value=value),self.assertRaises(AssertionError):validate_paired(value,SOURCE,'123')
 def test_service_error_is_not_missing_reference(self):
  with patch('prepare_release_draft.subprocess.run',return_value=SimpleNamespace(returncode=1,stderr='gh: server failure (HTTP 500)',stdout='')):
   with self.assertRaises(RuntimeError):optional_api('repos/owner/repo/git/ref/tags/v0.2.27')
  with patch('prepare_release_draft.subprocess.run',return_value=SimpleNamespace(returncode=1,stderr='gh: Not Found (HTTP 404)',stdout='')):
   self.assertIsNone(optional_api('repos/owner/repo/git/ref/tags/v0.2.27'))

 def test_real_source_and_two_hours_required(self):
  value=dict(completed=True,acceptance_passed=True,hibernation_acceptance=True,baseline=False,diagnostic_pilot=False,source=SOURCE,build_run='123',test_source='b'*40,platform='win32',requested_seconds=7200,wall_seconds=7200.1,samples_count=1438)
  validate_resource(value,SOURCE,'123','b'*40)
  for key,bad in [('wall_seconds',7199.9),('source','c'*40),('diagnostic_pilot',True),('baseline',True),('samples_count',12),('acceptance_passed',False)]:
   with self.subTest(key=key),self.assertRaises(AssertionError):validate_resource(dict(value,**{key:bad}),SOURCE,'123','b'*40)
 def test_draft_is_found_in_authenticated_listing_after_tag_endpoint_404(self):
  import json
  missing=SimpleNamespace(returncode=1,stderr='gh: Not Found (HTTP 404)',stdout='')
  found=SimpleNamespace(returncode=0,stderr='',stdout=json.dumps([{'tag_name':'v0.2.27','draft':True,'id':123}]))
  with patch('prepare_release_draft.subprocess.run',side_effect=[missing,found]):
   self.assertEqual(optional_api('repos/owner/repo/releases/tags/v0.2.27')['id'],123)
 def test_failed_draft_listing_is_never_treated_as_no_release(self):
  missing=SimpleNamespace(returncode=1,stderr='gh: Not Found (HTTP 404)',stdout='')
  failed=SimpleNamespace(returncode=1,stderr='HTTP 500',stdout='')
  with patch('prepare_release_draft.subprocess.run',side_effect=[missing,failed]),self.assertRaises(RuntimeError):
   optional_api('repos/owner/repo/releases/tags/v0.2.27')
 def test_existing_public_release_never_written(self):
  with tempfile.TemporaryDirectory() as d:
   notes=pathlib.Path(d)/'notes';notes.write_text('notes');writes=[]
   def read(path):return {'object':{'type':'commit','sha':SOURCE}} if '/git/ref/' in path else {'draft':False}
   with self.assertRaises(AssertionError):ensure_draft('owner/repo','v0.2.27',SOURCE,notes,lambda *a:writes.append(a),read)
   self.assertEqual(writes,[])
 def test_existing_wrong_tag_never_retargeted(self):
  with tempfile.TemporaryDirectory() as d:
   notes=pathlib.Path(d)/'notes';notes.write_text('notes');writes=[]
   with self.assertRaises(AssertionError):ensure_draft('owner/repo','v0.2.27',SOURCE,notes,lambda *a:writes.append(a),lambda p:{'object':{'type':'commit','sha':'c'*40}})
   self.assertEqual(writes,[])
 def test_missing_candidate_becomes_only_a_draft(self):
  with tempfile.TemporaryDirectory() as d:
   notes=pathlib.Path(d)/'notes';notes.write_text('notes');state={};writes=[]
   def read(path):return state.get('ref') if '/git/ref/' in path else state.get('release')
   def invoke(*args):
    writes.append(args)
    if args[0]=='api':state['ref']={'object':{'type':'commit','sha':SOURCE}}
    else:state['release']={'draft':True}
   ensure_draft('owner/repo','v0.2.27',SOURCE,notes,invoke,read)
   self.assertEqual(len(writes),2);self.assertIn('--draft',writes[1]);self.assertNotIn('--draft=false',writes[1])
class OwnerScopedPlaybackDeferral(unittest.TestCase):
 def setUp(self):
  import json
  from prepare_release_draft import validate_public_playback_deferral
  self.validate=validate_public_playback_deferral
  root=pathlib.Path(__file__).resolve().parents[1]
  self.state=json.loads((root/'docs/verification/0.2.30/acceptance-state.json').read_text())
  self.baseline=json.loads((root/'docs/verification/0.2.29/light-functional-home-summary.json').read_text())
  self.public=json.loads((root/'docs/verification/0.2.29/release-public.json').read_text())
 def check(self,state=None,version='0.2.30',source='2c0dc1bef7e7d1971892d34f1271d75f1b7e8159',build='47131291280',changed=()):
  return self.validate(state or self.state,version,source,build,changed,self.baseline,self.public)
 def test_approved_ui_release_never_claims_current_public_playback(self):
  receipt=self.check(changed=['desktop/src/App.tsx','desktop/src-tauri/src/cef_native_focus.rs'])
  self.assertEqual(receipt['status'],'deferred_by_owner')
  self.assertIs(receipt['new_binary_public_playback_verified'],False)
 def test_approval_is_not_portable_to_another_version_source_or_build(self):
  for args in ({'version':'0.2.31'},{'source':'f'*40},{'build':'47131291281'}):
   with self.subTest(args=args),self.assertRaises(AssertionError):self.check(**args)
 def test_soft_ui_candidate_requires_its_own_approval_and_never_claims_playback(self):
  import copy
  state=copy.deepcopy(self.state)
  candidate=('0.2.32','e4d8b23367962dec4900b110dd14fe86222bdff9','47780036360')
  approval=state['release_policy']['public_playback_deferral']
  approval.update(version=candidate[0],source=candidate[1],build_run=candidate[2],authorized=False)
  with self.assertRaisesRegex(AssertionError,'Owner playback deferral missing'):
   self.validate(state,*candidate,[],self.baseline,self.public)
  approval['authorized']=True
  receipt=self.validate(state,*candidate,['desktop/src/softDesign.css','desktop/src-tauri/src/cef_site_info.rs'],self.baseline,self.public)
  self.assertIs(receipt['new_binary_public_playback_verified'],False)
  with self.assertRaises(AssertionError):
   self.validate(state,candidate[0],candidate[1],'47388861526',[],self.baseline,self.public)
  with self.assertRaises(AssertionError):
   self.validate(state,*candidate,['desktop/src-tauri/src/cef_youtube.rs'],self.baseline,self.public)
 def test_media_changes_or_false_acceptance_and_unapproved_policy_refused(self):
  import copy
  for path in ('desktop/src-tauri/src/youtube_light_http.rs','desktop/resources/player.js','tools/package_youtube_components.py','third_party/player/data'):
   with self.subTest(path=path),self.assertRaises(AssertionError):self.check(changed=[path])
  for kind in ('unauthorized','performance','memory','claimed_playback','claimed_performance'):
   bad=copy.deepcopy(self.state)
   if kind=='unauthorized':bad['release_policy']['public_playback_deferral']['authorized']=False
   elif kind=='performance':bad['release_policy']['performance_claim']=True
   elif kind=='memory':bad['release_policy']['memory_process_changed']=True
   elif kind=='claimed_playback':bad['public_youtube']['playback_accepted']=True
   else:bad['paired_public_measurement']={'accepted':True}
   with self.subTest(kind=kind),self.assertRaises(AssertionError):self.check(state=bad)
 def test_invalid_prior_baseline_does_not_authorize_deferral(self):
  self.public['source']='f'*40
  with self.assertRaises(AssertionError):self.check()

if __name__=='__main__':unittest.main()
