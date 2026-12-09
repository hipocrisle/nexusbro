"""CI-only: wait for actual candidate evidence, then prepare an immutable draft.

The workflow supplies its repository GITHUB_TOKEN, preventing a recursive tag
build. This helper never publishes or edits an existing public release.
"""
import hashlib,json,math,os,pathlib,re,subprocess,tempfile,time


def gh(*args):
    result=subprocess.run(['gh',*map(str,args)],capture_output=True,text=True)
    if result.returncode:
        detail=' '.join(result.stderr.strip().splitlines())[:240]
        raise RuntimeError('GitHub request failed (exit '+str(result.returncode)+'): '+detail)
    return result.stdout


def optional_api(path):
    result=subprocess.run(['gh','api',path],capture_output=True,text=True)
    if result.returncode:
        if '(HTTP 404)' in result.stderr:
            release=re.fullmatch(r'(repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases)/tags/(v[0-9]+\.[0-9]+\.[0-9]+)',path)
            if release:
                # The by-tag endpoint omits drafts. The authenticated release
                # listing includes them; never create a duplicate draft from 404.
                for page in range(1,11):
                    listing=subprocess.run(['gh','api',release[1]+f'?per_page=100&page={page}'],capture_output=True,text=True)
                    if listing.returncode:raise RuntimeError('Draft release listing failed')
                    rows=json.loads(listing.stdout)
                    assert isinstance(rows,list) and len(rows)<=100,'Draft release listing invalid'
                    matches=[row for row in rows if row.get('tag_name')==release[2]]
                    assert len(matches)<=1,'Draft release identity ambiguous'
                    if matches:return matches[0]
                    if len(rows)<100:return None
                raise RuntimeError('Draft release listing incomplete')
            return None
        raise RuntimeError('GitHub optional read failed; not treated as missing')
    return json.loads(result.stdout)


def validate_resource(value,source,build,test_source):
    assert all(value.get(k) is True for k in ('completed','acceptance_passed','hibernation_acceptance')),'Resource acceptance incomplete'
    assert value.get('baseline') is False and value.get('diagnostic_pilot') is False,'Resource diagnostic cannot substitute for acceptance'
    assert value.get('source')==source and str(value.get('build_run'))==build and value.get('test_source')==test_source,'Resource source mismatch'
    assert value.get('platform')=='win32' and value.get('requested_seconds')==7200,'Wrong resource platform or duration'
    elapsed=value.get('wall_seconds');assert type(elapsed) in (int,float) and math.isfinite(elapsed) and elapsed>=7200,'Two real hours required'
    assert type(value.get('samples_count')) is int and value['samples_count']>=1437,'Incomplete resource samples'



def validate_paired(value, source, build):
    """An incomplete or diagnostic comparison must block all release writes."""
    assert value.get('accepted') is True, 'Mandatory paired YouTube measurement missing'
    assert value.get('source') == source and str(value.get('build_run')) == build, 'Paired candidate mismatch'
    assert value.get('diagnostic_only') is False, 'Diagnostic playback is not paired acceptance'
    assert value.get('comparison_valid') is True and value.get('measurement_valid') is True, 'Paired comparison incomplete'
    assert value.get('order') == ['light', 'normal', 'normal', 'light'], 'Four paired arms required'
    assert value.get('normal_owned_exit_all') is True, 'Paired process cleanup unproven'
    assert value.get('same_video_quality_decoder') is True, 'Paired playback conditions unproven'
    assert value.get('raw_report_sha256') and re.fullmatch('[0-9a-f]{64}', value['raw_report_sha256']), 'Paired evidence digest missing'



def validate_paired_report(value, source, build):
    assert all(value.get(k) is True for k in ('completed','measurement_valid','comparison_valid','accepted_measurement','acceptance_passed')), 'Raw paired report incomplete'
    assert value.get('diagnostic_only') is False and value.get('fixture_used') is False, 'Raw diagnostic cannot substitute for public playback'
    assert value.get('desktop_source')==source and str(value.get('producer_run'))==build, 'Raw paired source mismatch'
    provenance=value.get('provenance',{})
    assert provenance.get('order')==['light','normal','normal','light'] and provenance.get('video_id')=='M7lc1UVf-VE', 'Wrong paired protocol'
    assert provenance.get('warmup_seconds')==30 and provenance.get('measurement_seconds')==90 and provenance.get('sample_period_seconds')==5, 'Paired windows shortened'
    assert provenance.get('min_continuous_stable_seconds')==30 and provenance.get('warmup_max_elapsed_seconds')==90 and provenance.get('measurement_start_content_position')==60, 'Fixed segment warmup protocol missing'
    assert provenance.get('audio_output_policy_match_proven') is True, 'Paired audio policy unknown'
    assert re.fullmatch('[0-9a-f]{64}',provenance.get('exe_sha256','')), 'Paired binary digest missing'
    assert provenance.get('expected_width')==1280 and provenance.get('expected_height')==720, 'Paired quality differs from declared 720p protocol'
    duration=provenance.get('expected_duration');fps=provenance.get('expected_fps')
    assert type(duration) in (int,float) and math.isfinite(duration) and duration>=180 and type(fps) in (int,float) and math.isfinite(fps) and 1<=fps<=120, 'Paired media metadata missing'
    arms=value.get('arms',[])
    assert [a.get('mode') for a in arms]==provenance['order'], 'Missing paired arms'
    decoder=arms[0].get('decode');assert isinstance(decoder,dict) and decoder.get('decode_mode')=='software' and decoder.get('platform_decoder') is False, 'Paired decoder unknown'
    starts=[]
    for arm in arms:
        assert arm.get('warmup_continuous_seconds',0)>=30 and arm.get('warmup_continuous_media_seconds',0)>=30 and 30<=arm.get('warmup_wall_seconds',0)<=90, 'Continuous warmup incomplete'
        assert type(arm.get('preparation_wall_seconds')) in (int,float) and math.isfinite(arm['preparation_wall_seconds']) and arm['preparation_wall_seconds']>=arm['warmup_wall_seconds'], 'Preparation cost omitted'
        assert arm.get('stage')=='complete' and arm.get('cleanup_completed') is True and arm.get('decode')==decoder, 'Paired arm incomplete or decoder mismatch'
        exit=arm.get('owned_exit',{})
        assert exit.get('parent_normal_exit') is True and exit.get('all_known_native_executions_exited') is True, 'Paired exit incomplete'
        assert arm.get('audio_policy_proven') is True and arm.get('audio_policy')=={'volume':1,'muted':False,'default_sink':True}, 'Paired audio mismatch'
        metrics=arm.get('metrics',{})
        for key in ('measurement_seconds','media_seconds','measurement_start_position','measurement_end_position','observed_fps','cpu_core_percent','peak_private_bytes','peak_rss_bytes','dropped_ratio'):
            v=metrics.get(key);assert type(v) in (int,float) and math.isfinite(v) and v>=0, 'Paired metric absent or invalid'
        assert metrics['measurement_seconds']>=89 and metrics['media_seconds']>=89, 'Paired measurement too short'
        assert type(arm.get('measurement_samples')) is int and arm['measurement_samples']>=19, 'Paired samples missing'
        assert abs(metrics['observed_fps']-fps)<=max(2,fps*.1), 'Paired frame rate mismatch'
        first,last=arm.get('first_video_state',{}),arm.get('last_video_state',{})
        for snapshot in (first,last):
            assert snapshot.get('video_width')==1280 and snapshot.get('video_height')==720 and snapshot.get('playing') is True, 'Actual paired geometry or playback mismatch'
            assert type(snapshot.get('duration')) in (int,float) and math.isfinite(snapshot['duration']) and abs(snapshot['duration']-duration)<=2, 'Actual paired duration mismatch'
        assert last.get('decoded',0)>first.get('decoded',0) and last.get('position',0)-first.get('position',0)>=89, 'Paired frame/clock advancement missing'
        starts.append(metrics['measurement_start_position'])
    assert min(starts)>=60 and max(starts)<=62 and max(starts)-min(starts)<=2, 'Paired video sections differ'


NATIVE_REQUIRED={
 'runtime':('Native Windows first-script timezone gate before long runtime acceptance','Native Windows original-request popup gate','Native browser essentials of the same Windows installer','Native Windows prepare-update drains engines before runtime','Extract installer and check actual Windows screen','Native Windows media playback lock and normal exit','Native Windows custom-timezone quality subtitles and real fullscreen acceptance','Native Windows saved-download open and folder actions','Native Windows page save and offline MHTML reopen','Native Windows per-tab routes and trusted HTTPS','Actual whole-Super sleep, guarded media, isolated profiles and wake (Windows reuse)'),
 'Native Linux from existing matching binary':('Native Linux first-script timezone gate before long runtime acceptance','Native Linux original-request popup gate','Verify native media and normal owned exit with typed diagnostics','Native Linux custom-timezone quality subtitles and real fullscreen acceptance','Verify ordinary download status and saved-file actions','Verify native page save and offline MHTML reopen','Actual whole-Super sleep, guarded media, isolated profiles and wake (Linux reuse)','Native per-tab routes, isolated profiles and trusted HTTPS','Native encrypted vault, UI lock and two-device sync','Native browser essentials from exact existing binary','Native recovery sync and backup from exact existing binary'),
}
def validate_native_jobs(jobs, allow_producer=False):
    """Reuse jobs keep the historical name+step contract. Verified producer
    build jobs - only ever emitted by native_release_evidence.verified_native_jobs
    after its strict source/GH checks - keep their REAL matrix names and are
    validated against PRODUCER_REQUIRED per platform. A raw GHA listing can
    never claim producer evidence: outside the verified path the flag itself
    rejects, and a producer flag on any other job name rejects too."""
    covered=set()
    if allow_producer:
        from native_release_evidence import JOB_NAMES,PRODUCER_JOB_NAMES,PRODUCER_REQUIRED
        known=set(PRODUCER_JOB_NAMES.values())
        assert all(j.get('name') in known for j in jobs if j.get('producer_build') is True),'Producer evidence with unexpected job name'
        for platform,reuse_name in JOB_NAMES.items():
            name=PRODUCER_JOB_NAMES[platform]
            matches=[j for j in jobs if j.get('name')==name and j.get('producer_build') is True]
            if not matches:continue
            assert len(matches)==1,'Fresh native job incomplete: '+name
            job=matches[0]
            assert job.get('status')=='completed' and job.get('conclusion')=='success','Fresh native job incomplete: '+name
            for title in PRODUCER_REQUIRED[platform]:
                steps=[s for s in job.get('steps',[]) if s.get('name')==title]
                assert len(steps)==1 and steps[0].get('status')=='completed' and steps[0].get('conclusion')=='success','Mandatory native check missing or skipped: '+title
            covered.add(reuse_name)
    else:
        assert not any(j.get('producer_build') is True for j in jobs),'Producer evidence outside the verified path'
    for name,required in NATIVE_REQUIRED.items():
        if name in covered:continue
        matches=[j for j in jobs if j.get('name')==name]
        assert len(matches)==1 and matches[0].get('status')=='completed' and matches[0].get('conclusion')=='success', 'Fresh native job incomplete: '+name
        for title in required:
            steps=[s for s in matches[0].get('steps',[]) if s.get('name')==title]
            assert len(steps)==1 and steps[0].get('status')=='completed' and steps[0].get('conclusion')=='success', 'Mandatory native check missing or skipped: '+title


def ensure_draft(repo,tag,source,notes,invoke=gh,read=optional_api):
    assert re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo) and re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+',tag)
    assert re.fullmatch(r'[0-9a-f]{40}',source) and pathlib.Path(notes).is_file()
    ref=read(f'repos/{repo}/git/ref/tags/{tag}')
    if ref is not None:assert ref.get('object',{}).get('type')=='commit' and ref['object'].get('sha')==source,'Immutable tag differs from accepted build'
    release=read(f'repos/{repo}/releases/tags/{tag}')
    if release is not None:assert release.get('draft') is True,'Refuse replacing a public release'
    if ref is None:
        invoke('api','--method','POST',f'repos/{repo}/git/refs','-f','ref=refs/tags/'+tag,'-f','sha='+source)
        ref=read(f'repos/{repo}/git/ref/tags/{tag}')
        assert ref and ref.get('object',{}).get('type')=='commit' and ref['object'].get('sha')==source,'Created tag identity unconfirmed'
    if release is None:
        invoke('release','create',tag,'--repo',repo,'--verify-tag','--target',source,'--title','NexusBro '+tag[1:],'--draft','--notes-file',str(notes))
    release=read(f'repos/{repo}/releases/tags/{tag}')
    assert release and release.get('draft') is True,'Draft identity unconfirmed'


def validate_runtime_bindings(build,linux,windows):
    assert type(build) is str and re.fullmatch(r'[1-9][0-9]*',build),'Producer build identity invalid'
    assert linux==build and windows==build,'Both native runtimes must use the exact producer build'


def validate_light_binary(light,verified_binary_sha256):
    assert light.get('binary_sha256')==verified_binary_sha256,'Public light playback binary differs from the verified producer artifact'


def release_gates(state):
    """Declared release policy; absence means the strict historical behavior."""
    policy=state.get('release_policy')
    if policy is None:return ('full',True,True)
    assert isinstance(policy,dict),'Release policy invalid'
    mode=policy.get('mode');performance=policy.get('performance_claim');memory=policy.get('memory_process_changed')
    assert mode in ('full','functional'),'Release policy mode invalid'
    assert type(performance) is bool and type(memory) is bool,'Release policy flags undeclared'
    return (mode,mode=='full' or performance,mode=='full' or memory)


PLAYBACK_PATHS=('default_vp9','default_compatible_same_height')
# Known public proof clips with their exact geometry and duration. The
# compatible path never accepts other content or another resolution.
KNOWN_PLAYBACK_VIDEOS={'M7lc1UVf-VE':(1280,720,1343.6),'Qmw2fD-bj1g':(1920,1080,2053.583333)}


def release_playback_path(state):
    """Declared playback path; absence means the strict default VP9 path.
    The summary alone can never elect the permissive mode - only this policy."""
    policy=state.get('release_policy')
    if policy is None:return 'default_vp9'
    assert isinstance(policy,dict),'Release policy invalid'
    path=policy.get('playback_path','default_vp9')
    assert path in PLAYBACK_PATHS,'Release playback path invalid'
    return path


def validate_public_playback_deferral(state,version,source,build,changed,baseline,public):
    """Candidate-bound exception for a native-accepted UI release.

    Historical playback remains historical: this never accepts playback of
    the new binary. Each candidate also needs its own explicit policy record;
    a historical approval alone cannot authorize a different version or build.
    """
    candidates={
        ('0.2.30','2c0dc1bef7e7d1971892d34f1271d75f1b7e8159','47131291280'),
        ('0.2.31','6986acab3f8901a3ea3e780fad4859b393de5a6a','47399832830'),
        ('0.2.32','e4d8b23367962dec4900b110dd14fe86222bdff9','47780036360'),
        ('0.2.33','bd54fdc05f0203b32ebcac6af0b0aad9c584c344','48288389577'),
    }
    assert (version,source,str(build)) in candidates,'Playback deferral candidate mismatch'
    assert release_gates(state)==('functional',False,False),'Playback deferral cannot waive performance or memory changes'
    approval=state['release_policy'].get('public_playback_deferral')
    assert isinstance(approval,dict) and approval.get('authorized') is True and approval.get('authorization_type')=='owner_instruction','Owner playback deferral missing'
    assert (approval.get('version'),approval.get('source'),str(approval.get('build_run')))==(version,source,str(build)),'Owner playback deferral is not candidate-bound'
    previous='cb06cf3193c8f9f60e702169c4869a1036e630de'
    assert approval.get('baseline_version')=='0.2.29' and approval.get('baseline_source')==previous,'Playback baseline mismatch'
    assert state.get('public_youtube',{}).get('playback_accepted') is False,'Deferred playback must not be reported accepted'
    assert state.get('paired_public_measurement',{}).get('accepted') is not True,'Deferred playback cannot claim performance acceptance'
    assert public.get('version')=='0.2.29' and public.get('source')==previous and str(public.get('build_run'))=='46676109338' and public.get('public_updater_verified') is True,'Previous public release is unverified'
    media=[p for p in changed if p.startswith(('desktop/','tools/','third_party/')) and ('youtube' in p.lower() or '/player' in p.lower() or p.startswith(('third_party/','desktop/src-tauri/resources/','desktop/src-tauri/binaries/')))]
    assert not media,'YouTube implementation or packaged media inputs changed'
    validate_functional_playback(baseline,previous,'46676109338',baseline.get('binary_sha256'),expected_path='default_compatible_same_height')
    return {'status':'deferred_by_owner','new_binary_public_playback_verified':False,
            'version':version,'source':source,'build_run':str(build),
            'baseline_version':'0.2.29','baseline_source':previous,
            'youtube_implementation_unchanged':True,'native_acceptance_required':True}


def validate_functional_playback(value,source,build,verified_binary_sha256,expected_path='default_vp9'):
    """Real two-minute playback on the policy-declared path. Never a
    performance comparison: buffering is disclosed per event, nothing claims
    uninterrupted playback. The default path stays VP9-only; the compatible
    path additionally allows ONE automatic same-height codec recovery and
    never presents an AV1 stream as the default VP9 one."""
    assert expected_path in PLAYBACK_PATHS,'Expected playback path invalid'
    assert value.get('desktop_source')==source and str(value.get('producer_run'))==build,'Functional candidate mismatch'
    assert value.get('binary_sha256')==verified_binary_sha256,'Functional binary differs from the verified producer artifact'
    assert value.get('performance_comparison_accepted') is False,'Functional proof must not claim a performance comparison'
    if expected_path=='default_vp9':
        assert value.get('quality_selection')=='default_vp9','Functional proof must use the default VP9 path'
        width,height,known_duration=KNOWN_PLAYBACK_VIDEOS['M7lc1UVf-VE']
        allowed_pairs={('vp9','vpx')}
    else:
        assert value.get('quality_selection')=='default_compatible_same_height','Compatible proof must declare the compatible path'
        attempts=value.get('automatic_format_attempts')
        assert type(attempts) is int and 0<=attempts<=1,'Automatic format attempts must be a bounded integer'
        assert value.get('no_owner_intervention') is True,'Compatible proof requires zero owner intervention'
        video=value.get('video_id')
        assert video in KNOWN_PLAYBACK_VIDEOS,'Compatible proof content is not a known public clip'
        width,height,known_duration=KNOWN_PLAYBACK_VIDEOS[video]
        requested=value.get('requested_height')
        assert type(requested) is int and requested==height,'Requested height differs from the known content height'
        allowed_pairs={('vp9','vpx'),('av1','dav1d')}
    playback=value.get('functional_playback',{})
    assert playback.get('completed') is True,'Functional playback incomplete'
    played=playback.get('played_media_seconds');wall=playback.get('wall_seconds')
    assert type(played) in (int,float) and math.isfinite(played) and played>=120,'Functional playback too short'
    assert type(wall) in (int,float) and math.isfinite(wall) and 120<=wall<=180,'Functional wall bound violated'
    first=playback.get('first_state',{});last=playback.get('last_state',{})
    for snapshot in (first,last):
        assert snapshot.get('video_width')==width and snapshot.get('video_height')==height,'Functional geometry differs'
    duration=last.get('duration')
    assert type(duration) in (int,float) and math.isfinite(duration) and abs(duration-known_duration)<=2 and first.get('duration')==duration,'Functional duration unstable'
    assert type(first.get('position')) in (int,float) and type(last.get('position')) in (int,float),'Functional positions invalid'
    assert abs((last['position']-first['position'])-played)<=0.5,'Functional played seconds do not match positions'
    assert first.get('playing') is True and last.get('playing') is True,'Functional playback endpoints are not playing'
    assert math.isfinite(first['position']) and math.isfinite(last['position']) and 0<=first['position']<last['position']<=duration,'Functional positions outside content'
    decoded_first=first.get('decoded');decoded_last=last.get('decoded')
    assert type(decoded_first) is int and type(decoded_last) is int and decoded_last>decoded_first,'Functional frames did not advance'
    decode=value.get('decode',{})
    assert (decode.get('codec'),decode.get('decoder')) in allowed_pairs and decode.get('decode_mode')=='software' and decode.get('platform_decoder') is False and decode.get('video_pipelines')==1,'Functional decode facts differ'
    owned=value.get('owned_exit',{})
    assert all(owned.get(k) is True for k in ('parent_normal_exit','all_known_native_executions_exited','actual_app_identity_bound','actual_app_execution_exited','launcher_exit_zero')),'Functional owned exit unproven'
    assert value.get('cleanup_completed') is True,'Functional cleanup incomplete'
    events=playback.get('buffer_events')
    assert isinstance(events,list) and len(events)<=64,'Functional buffer events unbounded'
    for event in events:
        duration_seconds=event.get('duration_seconds')
        assert type(duration_seconds) in (int,float) and math.isfinite(duration_seconds) and 0<=duration_seconds<=20,'Functional stall bound violated'
        assert event.get('resumed_without_input') is True,'Functional stall without self-resume'


def main():
    assert os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch','Preparation is CI-only'
    repo=os.environ['REPO'];tag=os.environ['TAG'];build=os.environ['BUILD_RUN']
    assert repo==os.environ['GITHUB_REPOSITORY'] and re.fullmatch(r'[1-9][0-9]*',build)
    evidence_request=os.environ.get('NATIVE_EVIDENCE','')
    if not evidence_request:
        validate_runtime_bindings(build,os.environ.get('LINUX_RUNTIME_BUILD'),os.environ.get('WINDOWS_RUNTIME_BUILD'))
        assert os.environ.get('LINUX_RUNTIME_RESULT')=='success','Fresh exact-source Linux acceptance required'
    version=tag.removeprefix('v');assert re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+',tag)
    assert json.loads(pathlib.Path('desktop/src-tauri/tauri.conf.json').read_text())['version']==version,'Candidate version mismatch'
    state=json.loads(pathlib.Path('docs/verification',version,'acceptance-state.json').read_text())
    metadata=json.loads(gh('run','view',build,'--repo',repo,'--json','status,headSha'))
    assert metadata['status']=='completed' and state['candidate']['source']==metadata['headSha'] and str(state['candidate']['build_run'])==build
    source=metadata['headSha']
    current=os.environ['GITHUB_RUN_ID'];assert re.fullmatch('[1-9][0-9]*',current)
    if evidence_request:
        assert len(evidence_request)<=512,'Native evidence request too large'
        from native_release_evidence import verified_native_jobs
        native_jobs=verified_native_jobs(repo,build,source,current,json.loads(evidence_request))
    else:
        native=json.loads(gh('api',f'repos/{repo}/actions/runs/{current}/jobs?filter=latest&per_page=100'))
        assert native.get('total_count',101)<=100, 'Native job listing incomplete'
        native_jobs=native['jobs']
    validate_native_jobs(native_jobs,allow_producer=bool(evidence_request))
    mode,need_abba,need_soak=release_gates(state)
    playback_deferral=None
    if state.get('release_policy',{}).get('public_playback_deferral') is not None:
        previous='cb06cf3193c8f9f60e702169c4869a1036e630de'
        subprocess.run(['git','fetch','--no-tags','origin',previous],check=True)
        changed=subprocess.check_output(['git','diff','--name-only',previous,source],text=True).splitlines()
        baseline_root=pathlib.Path('docs/verification/0.2.29')
        playback_deferral=validate_public_playback_deferral(state,version,source,build,changed,
            json.loads((baseline_root/'light-functional-home-summary.json').read_text()),
            json.loads((baseline_root/'release-public.json').read_text()))
    # Bind the measured ELF to the actual producer artifact, not just a SHA
    # string supplied by a report. This binding ALWAYS runs, in every mode.
    with tempfile.TemporaryDirectory(prefix='nb-paired-binary-') as directory:
        gh('run','download',build,'--repo',repo,'--name','nexusbro-linux-runtime','--dir',directory)
        binaries=[p for p in pathlib.Path(directory).rglob('*') if p.is_file()]
        assert len(binaries)==1 and binaries[0].name=='nexusbro' and binaries[0].stat().st_size<=128*1024*1024, 'Unexpected producer binary artifact'
        verified_binary_sha256=hashlib.sha256(binaries[0].read_bytes()).hexdigest()
    if need_abba:
        validate_paired(state.get('paired_public_measurement',{}),source,build)
        paired_path=pathlib.Path('docs/verification',version,'paired-home-result.json')
        assert paired_path.is_file() and not paired_path.is_symlink() and paired_path.stat().st_size<=1024*1024, 'Raw paired report missing'
        paired_bytes=paired_path.read_bytes()
        assert hashlib.sha256(paired_bytes).hexdigest()==state['paired_public_measurement']['raw_report_sha256'], 'Raw paired evidence digest mismatch'
        paired_report=json.loads(paired_bytes)
        validate_paired_report(paired_report,source,build)
        assert verified_binary_sha256==paired_report['provenance']['exe_sha256'], 'Measured binary differs from actual build artifact'
    elif playback_deferral is None:
        # Without an ABBA measurement a performance acceptance can never be
        # claimed; the functional proof replaces it, never imitates it.
        assert state.get('paired_public_measurement',{}).get('accepted') is not True,'Performance accepted cannot be claimed without ABBA'
        functional_path=pathlib.Path('docs/verification',version,'light-functional-home-summary.json')
        assert functional_path.is_file() and not functional_path.is_symlink() and functional_path.stat().st_size<=1024*1024,'Functional playback evidence missing'
        validate_functional_playback(json.loads(functional_path.read_text()),source,build,verified_binary_sha256,expected_path=release_playback_path(state))
    if playback_deferral is None:
        light=json.loads(pathlib.Path('docs/verification',version,'light-home-summary.json').read_text())
        validate_light_binary(light,verified_binary_sha256)
        assert light.get('desktop_source')==source and str(light.get('producer_run'))==build
        assert light.get('completed') is True and light.get('playing_observed') is True and light.get('extraction_completed') is True and light.get('decoded_frames_advanced') is True and light.get('position_delta_seconds',0)>=8
        delta=light['position_delta_seconds'];assert type(delta) in (int,float) and math.isfinite(delta) and delta>=8
        assert light['last_light_state']['decoded']>light['first_light_state']['decoded'] and light['last_light_state']['position']-light['first_light_state']['position']>=8
        assert light.get('owned_exit',{}).get('parent_normal_exit') is True and light['owned_exit'].get('all_known_native_executions_exited') is True,'Public light playback exit unproven'
    out=pathlib.Path('.dev-check/publish');out.mkdir(parents=True,exist_ok=True)
    if evidence_request:
        (out/'native-evidence.json').write_text(json.dumps({'source':source,'build_run':build,'verification_run':current,'evidence_runs':json.loads(evidence_request),'all_required_native_checks_verified':True,'public_playback':playback_deferral or {'status':'verified_on_current_binary'}},indent=2)+'\n')
    if need_soak:
        resource=str(state['resource_soak_pending']['run']);assert re.fullmatch('[1-9][0-9]*',resource)
        deadline=time.monotonic()+2700
        while True:
            record=json.loads(gh('run','view',resource,'--repo',repo,'--json','status,conclusion,headSha'))
            if record['status']=='completed':
                assert record['conclusion']=='success','Resource run did not pass';break
            assert time.monotonic()<deadline,'Resource acceptance wait expired'
            time.sleep(30)
        with tempfile.TemporaryDirectory(prefix='nb-release-resource-') as directory:
            gh('run','download',resource,'--repo',repo,'--name','resource-soak-windows-two-hours','--dir',directory)
            files=list(pathlib.Path(directory).rglob('results.json'));assert len(files)==1 and files[0].stat().st_size<=2*1024*1024
            value=json.loads(files[0].read_text());validate_resource(value,source,build,record['headSha'])
        receipt={k:value[k] for k in ('source','test_source','build_run','platform','completed','acceptance_passed','hibernation_acceptance','wall_seconds','requested_seconds','samples_count','exe_sha256','package_sha256')}
        receipt['run']=resource;(out/'resource-acceptance.json').write_text(json.dumps(receipt,indent=2)+'\n')
        resource_verified=True
    else:
        # Honest receipt: no two-hour soak was required by the declared policy
        # (memory/process unchanged); no acceptance is fabricated.
        (out/'resource-acceptance.json').write_text(json.dumps({'resource_soak':'not_required_by_policy','memory_process_changed':False},indent=2)+'\n')
        resource_verified=False
    ensure_draft(repo,tag,source,pathlib.Path('docs','RELEASE-'+version+'.md'))
    print(json.dumps({'candidate_draft_prepared':True,'release_mode':mode,'performance_claim':need_abba,'resource_acceptance_verified':resource_verified,'public_light_playback_evidence_verified':playback_deferral is None,'public_playback_status':'deferred_by_owner' if playback_deferral else 'verified_on_current_binary','published':False}))

if __name__=='__main__':main()
