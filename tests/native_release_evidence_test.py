#!/usr/bin/env python3
"""Pure tests for native_release_evidence.verified_native_jobs (API mocked)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from native_release_evidence import (verified_native_jobs, EvidenceRejected,
                                     JOB_NAMES, PRODUCER_JOB_NAMES,
                                     PRODUCER_REQUIRED)

REPO = 'owner/repo'
BUILD = '45971903126'
SOURCE = 'b' * 40
CURRENT_RUN = '45999999999'
EVIDENCE = {'windows': '45992046638', 'linux': '45990676700'}
HEADS = {'windows': 'd' * 40, 'linux': 'e' * 40}
CURRENT_HEAD = 'c' * 40

RECIPE = ('jobs:\n  build:\n    steps: [build]\n  runtime:\n    steps: [win]\n'
          '  linux-runtime:\n    steps: [lin]\n  other:\n    x: 1\n')
STEPS = [{'name': 'Verify native page save and offline MHTML reopen',
          'status': 'completed', 'conclusion': 'success'}]
PRODUCER_STEPS = {p: [{'name': title, 'status': 'completed',
                       'conclusion': 'success'}
                      for title in PRODUCER_REQUIRED[p]]
                  for p in ('windows', 'linux')}
TS = '2026-11-27T11:00:00.1234567Z   '
WIN_LOG = TS + 'BUILD_RUN: ' + BUILD + '\n' + TS + 'other env\n'
LINUX_LOG = TS + 'BUILD_RUN: ' + BUILD + '\n' + TS + 'REQUEST: ' + BUILD + '\n'


def make_producer_jobs(**overrides):
    jobs = {p: [{'id': 2000 + i, 'name': PRODUCER_JOB_NAMES[p],
                 'status': 'completed', 'conclusion': 'success',
                 'steps': [dict(s) for s in PRODUCER_STEPS[p]]}]
            for i, p in enumerate(('windows', 'linux'))}
    for platform, entries in overrides.items():
        jobs[platform] = entries
    return jobs


def make_invoke(*, producer_head=SOURCE, producer_overrides=None,
                producer_jobs=None, producer_changed='', evidence_meta=None,
                jobs=None, logs=None, desktop_diff='', changed='',
                recipes=None, current_overrides=None, fetches=None):
    evidence_meta = evidence_meta or {}
    logs = logs or {'windows': WIN_LOG, 'linux': LINUX_LOG}
    jobs = jobs if jobs is not None else {
        p: [{'id': 1000 + i, 'name': JOB_NAMES[p], 'status': 'completed',
             'conclusion': 'success', 'steps': STEPS}]
        for i, p in enumerate(('windows', 'linux'))}
    producer_jobs = producer_jobs if producer_jobs is not None else make_producer_jobs()
    recipes = recipes or {}
    current = {'path': '.github/workflows/build.yml',
               'event': 'workflow_dispatch', 'head_sha': CURRENT_HEAD,
               'repository': {'full_name': REPO}}
    current.update(current_overrides or {})
    fetch_log = fetches if fetches is not None else []

    def meta(head, extra):
        value = {'status': 'completed', 'event': 'workflow_dispatch',
                 'path': '.github/workflows/build.yml', 'head_sha': head,
                 'repository': {'full_name': REPO}}
        value.update(extra)
        return value

    def invoke(command):
        if command[:2] == ['gh', 'api']:
            path = command[2].replace(f'repos/{REPO}/', '')
            if path == f'actions/runs/{CURRENT_RUN}':
                return json.dumps(current)
            if path == f'actions/runs/{BUILD}':
                return json.dumps(meta(producer_head, producer_overrides or {}))
            if path.startswith(f'actions/runs/{BUILD}/jobs'):
                return json.dumps({'total_count': len(producer_jobs['windows']) + len(producer_jobs['linux']),
                                   'jobs': producer_jobs['windows'] + producer_jobs['linux']})
            for platform, run_id in EVIDENCE.items():
                if path == f'actions/runs/{run_id}':
                    return json.dumps(meta(HEADS[platform],
                                           evidence_meta.get(platform, {})))
                if path.startswith(f'actions/runs/{run_id}/jobs'):
                    return json.dumps({'total_count': len(jobs[platform]),
                                       'jobs': jobs[platform]})
            if path.startswith('actions/jobs/'):
                job_id = int(path.split('/')[2])
                for platform, entries in jobs.items():
                    if any(e['id'] == job_id for e in entries):
                        return logs[platform]
                raise AssertionError('unknown job id')
            raise AssertionError('unexpected api ' + path)
        if command[:2] == ['git', 'rev-parse']:
            return CURRENT_HEAD + '\n'
        if command[:2] == ['git', 'fetch']:
            fetch_log.append(command[4])
            return ''
        if command[:2] == ['git', 'show']:
            ref = command[2]
            if ref.startswith(CURRENT_HEAD):
                return recipes.get('current', RECIPE)
            if ref.startswith(SOURCE):
                return recipes.get('producer', RECIPE)
            for platform, head in HEADS.items():
                if ref.startswith(head):
                    return recipes.get(platform, RECIPE)
            raise AssertionError('unexpected show ' + ref)
        if command[:2] == ['git', 'diff']:
            spec = command[3]
            if spec == f'{SOURCE}..{CURRENT_HEAD}' and len(command) == 4:
                return producer_changed
            if spec.startswith(SOURCE + '..'):
                return desktop_diff
            if spec == f'{HEADS["windows"]}..{CURRENT_HEAD}':
                return changed.get('windows', '') if isinstance(changed, dict) else changed
            if spec == f'{HEADS["linux"]}..{CURRENT_HEAD}':
                return changed.get('linux', '') if isinstance(changed, dict) else changed
            raise AssertionError('unexpected diff ' + spec)
        raise AssertionError('unexpected command ' + command)
    return invoke


def run(request=None, **kwargs):
    return verified_native_jobs(REPO, BUILD, SOURCE, CURRENT_RUN,
                                request or dict(EVIDENCE),
                                invoke=make_invoke(**kwargs))


class NativeEvidenceTest(unittest.TestCase):
    def test_happy_path_returns_normalized_jobs_and_fetches(self):
        fetches = []
        result = run(fetches=fetches)
        self.assertEqual([j['name'] for j in result],
                         [JOB_NAMES['windows'], JOB_NAMES['linux']])
        for job, platform in zip(result, ('windows', 'linux')):
            self.assertEqual((job['status'], job['conclusion']),
                             ('completed', 'success'))
            self.assertEqual(job['steps'], STEPS)
            self.assertEqual(job['evidence_run'], EVIDENCE[platform])
            self.assertEqual(job['evidence_head'], HEADS[platform])
        self.assertEqual(fetches, [SOURCE, HEADS['windows'], HEADS['linux']])

    def test_same_combined_run_for_both_platforms_is_allowed(self):
        combined = {'windows': EVIDENCE['windows'], 'linux': EVIDENCE['windows']}
        both = [{'id': 1, 'name': JOB_NAMES['windows'], 'status': 'completed',
                 'conclusion': 'success', 'steps': STEPS},
                {'id': 2, 'name': JOB_NAMES['linux'], 'status': 'completed',
                 'conclusion': 'success', 'steps': STEPS}]
        logs = {'windows': WIN_LOG + TS + 'REQUEST: ' + BUILD + '\n',
                'linux': WIN_LOG + TS + 'REQUEST: ' + BUILD + '\n'}
        result = verified_native_jobs(
            REPO, BUILD, SOURCE, CURRENT_RUN, combined,
            invoke=make_invoke(jobs={'windows': both, 'linux': both},
                               logs=logs))
        self.assertEqual(len(result), 2)

    def test_overall_run_failure_with_successful_target_job_is_allowed(self):
        result = run(evidence_meta={p: {'conclusion': 'failure'}
                                    for p in ('windows', 'linux')})
        self.assertEqual(len(result), 2)

    def test_linux_may_change_windows_physical_but_windows_may_not(self):
        result = run(changed={'windows': '',
                              'linux': 'tests/gui/windows_physical.py\n'})
        self.assertEqual(len(result), 2)
        with self.assertRaisesRegex(EvidenceRejected,
                                    'unexpected_change_since_evidence:windows'):
            run(changed={'windows': 'tests/gui/windows_physical.py\n',
                         'linux': ''})

    def test_publication_only_and_docs_changes_are_allowed(self):
        run(changed='tests/prepare_release_draft.py\n'
                    'docs/verification/0.2.27/acceptance-state.json\n'
                    'docs/RELEASE-0.2.28.md\n'
                    '.github/workflows/build.yml\n')
        for bad in ('docs/RELEASE-0.2.28.md.py\n', 'docs/RELEASE-notes.md\n',
                    'docs/RELEASE-0.2.28.txt\n', 'docs/RELEASE-0.2.28.mdx\n',
                    'docs/other.md\n', 'docs/scripts/publish.py\n'):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(EvidenceRejected,
                                            'unexpected_change_since_evidence'):
                    run(changed=bad)

    def test_producer_build_jobs_are_accepted_when_evidence_is_producer(self):
        result = run(request={'windows': BUILD, 'linux': BUILD})
        self.assertEqual([j['name'] for j in result],
                         [PRODUCER_JOB_NAMES['windows'],
                          PRODUCER_JOB_NAMES['linux']])
        for job, platform in zip(result, ('windows', 'linux')):
            self.assertIs(job.get('producer_build'), True)
            self.assertEqual((job['status'], job['conclusion']),
                             ('completed', 'success'))
            self.assertEqual(job['steps'], PRODUCER_STEPS[platform])
            self.assertEqual(job['evidence_run'], BUILD)
            self.assertEqual(job['evidence_head'], SOURCE)

    def test_mixed_producer_and_reuse_platforms(self):
        result = run(request={'windows': BUILD, 'linux': EVIDENCE['linux']})
        self.assertEqual(result[0]['name'], PRODUCER_JOB_NAMES['windows'])
        self.assertIs(result[0].get('producer_build'), True)
        self.assertEqual(result[1]['name'], JOB_NAMES['linux'])
        self.assertNotIn('producer_build', result[1])

    def test_producer_negatives(self):
        def with_step(platform, index, **kw):
            jobs = make_producer_jobs()
            jobs[platform][0]['steps'][index].update(kw)
            return jobs
        first_linux = len(PRODUCER_REQUIRED['windows'])
        cases = [
            ('producer_native_step_missing:windows',
             dict(producer_jobs=with_step('windows', 0, conclusion='skipped'))),
            ('producer_native_step_missing:windows',
             dict(producer_jobs=with_step('windows', 3, status='in_progress',
                                          conclusion=None))),
            ('producer_native_step_missing:linux',
             dict(producer_jobs=with_step('linux', first_linux and 2,
                                          conclusion='failure'))),
            ('producer_native_step_missing:linux',
             dict(producer_jobs={**make_producer_jobs(),
                  'linux': [dict(make_producer_jobs()['linux'][0],
                                steps=PRODUCER_STEPS['linux'][1:])]})),
            ('evidence_job_ambiguous:windows',
             dict(producer_jobs={'windows': [dict(make_producer_jobs()['windows'][0],
                     name=PRODUCER_JOB_NAMES['windows'] + '-extra')],
                                 'linux': make_producer_jobs()['linux']})),
            ('evidence_job_not_success:windows',
             dict(producer_jobs=make_producer_jobs(
                 windows=[dict(make_producer_jobs()['windows'][0],
                               conclusion='failure')]))),
            ('producer_mismatch',
             dict(producer_overrides={'event': 'push'})),
            ('producer_mismatch', dict(producer_head='f' * 40)),
            ('native_recipe_changed:windows',
             dict(recipes={'producer': RECIPE.replace('[build]', '[build2]')})),
            ('unexpected_change_since_evidence:windows',
             dict(producer_changed='desktop/src/App.tsx\n')),
            ('unexpected_change_since_evidence:windows',
             dict(producer_changed='tests/gui/tab_routes.py\n')),
        ]
        for expected, kwargs in cases:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(EvidenceRejected, expected):
                    run(request={'windows': BUILD, 'linux': BUILD}, **kwargs)
        run(request={'windows': BUILD, 'linux': BUILD},
            producer_changed='tests/prepare_release_draft.py\n'
                             'docs/verification/0.2.28/acceptance-state.json\n'
                             'docs/RELEASE-0.2.28.md\n'
                             '.github/workflows/build.yml\n')
        with self.assertRaisesRegex(EvidenceRejected,
                                    'unexpected_change_since_evidence'):
            run(request={'windows': BUILD, 'linux': BUILD},
                producer_changed='docs/RELEASE-0.2.28.md.py\n')

    def test_other_run_cannot_pretend_to_be_the_producer(self):
        # A non-producer evidence run whose jobs carry producer-style names
        # still goes through the reuse path and fails its job-name contract.
        pretending = {p: [{'id': 3000 + i, 'name': PRODUCER_JOB_NAMES[p],
                           'status': 'completed', 'conclusion': 'success',
                           'steps': PRODUCER_STEPS[p]}]
                      for i, p in enumerate(('windows', 'linux'))}
        with self.assertRaisesRegex(EvidenceRejected,
                                    'evidence_job_ambiguous:windows'):
            run(jobs=pretending)

    def test_producer_required_steps_match_the_actual_build_recipe(self):
        import yaml
        workflow = yaml.safe_load((Path(__file__).resolve().parents[1]
                                   / '.github' / 'workflows' / 'build.yml').read_text())
        job = workflow['jobs']['build']
        self.assertNotIn('name', job)  # default matrix naming keeps the exact names
        include = str(job['strategy']['matrix']['include'])
        for values in (('ubuntu-24.04', 'x86_64-unknown-linux-gnu', 'nexusbro-linux'),
                       ('windows-latest', 'x86_64-pc-windows-msvc', 'nexusbro-windows')):
            for value in values:
                self.assertIn(value, include)
        names = [s.get('name') for s in job['steps']]
        for platform, titles in PRODUCER_REQUIRED.items():
            self.assertEqual(len(set(titles)), len(titles), platform)
            for title in titles:
                self.assertEqual(names.count(title), 1, (platform, title))
                condition = str(job['steps'][names.index(title)].get('if', ''))
                if platform == 'windows':
                    self.assertNotIn("matrix.os == 'ubuntu-24.04'", condition)
                    self.assertNotIn("runner.os == 'Linux'", condition)
                else:
                    self.assertNotIn("matrix.os == 'windows-latest'", condition)
                    self.assertNotIn("runner.os == 'Windows'", condition)

    def test_negatives(self):
        both_jobs = lambda **kw: {p: [dict({'id': i, 'name': JOB_NAMES[p],
            'status': 'completed', 'conclusion': 'success',
            'steps': STEPS}, **kw)] for i, p in enumerate(('windows', 'linux'))}
        cases = [
            ('producer_mismatch', dict(producer_head='f' * 40)),
            ('evidence_producer_binding', dict(logs={'windows': TS + 'BUILD_RUN: 111\n' + TS + 'BUILD_RUN: ' + BUILD + '\n', 'linux': LINUX_LOG})),
            ('evidence_producer_binding', dict(logs={'windows': TS + 'no marker\n', 'linux': LINUX_LOG})),
            ('evidence_producer_binding', dict(logs={'windows': 'x BUILD_RUN: ' + BUILD + '\n', 'linux': LINUX_LOG})),
            ('evidence_linux_request_not_full', dict(logs={'windows': WIN_LOG, 'linux': TS + 'BUILD_RUN: ' + BUILD + '\n' + TS + 'REQUEST: {"core_only":true}\n'})),
            ('desktop_changed_before_evidence', dict(desktop_diff='desktop/src-tauri/src/lib.rs\n')),
            ('unexpected_change_since_evidence', dict(changed='desktop/src/App.tsx\n')),
            ('unexpected_change_since_evidence', dict(changed='tests/gui/tab_routes.py\n')),
            ('native_recipe_changed', dict(recipes={'windows': RECIPE.replace('[win]', '[win2]')})),
            ('evidence_job_not_success', dict(jobs={p: [{'id': 1, 'name': JOB_NAMES[p],
                'status': 'completed', 'conclusion': 'failure', 'steps': STEPS}]
                for p in ('windows', 'linux')})),
            ('evidence_job_ambiguous', dict(jobs={p: [
                {'id': 1, 'name': JOB_NAMES[p], 'status': 'completed',
                 'conclusion': 'success', 'steps': STEPS},
                {'id': 2, 'name': JOB_NAMES[p], 'status': 'completed',
                 'conclusion': 'success', 'steps': STEPS}] for p in ('windows', 'linux')})),
            ('evidence_steps_missing', dict(jobs=both_jobs(steps=[]))),
            ('current_run_invalid', dict(current_overrides={'event': 'push'})),
            ('current_run_invalid', dict(current_overrides={'head_sha': 'f' * 40})),
            ('current_run_invalid', dict(current_overrides={'repository': {'full_name': 'other/repo'}})),
            ('producer_mismatch', dict()),
        ]
        # repository mismatch для producer/evidence подаётся отдельно
        for expected, kwargs in cases[:-1]:
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(EvidenceRejected, expected):
                    run(**kwargs)

    def test_foreign_repository_meta_rejected(self):
        def foreign(command, _base=make_invoke()):
            if command[:2] == ['gh', 'api'] and command[2].endswith(f'actions/runs/{BUILD}'):
                return json.dumps({'status': 'completed', 'head_sha': SOURCE,
                                   'path': '.github/workflows/build.yml',
                                   'repository': {'full_name': 'evil/repo'}})
            return _base(command)
        with self.assertRaisesRegex(EvidenceRejected, 'producer_mismatch'):
            verified_native_jobs(REPO, BUILD, SOURCE, CURRENT_RUN, dict(EVIDENCE),
                                 invoke=foreign)

    def test_request_validation(self):
        for bad in (None, [], {'windows': '1'},
                    {'windows': '1', 'linux': '2', 'extra': '3'},
                    {'windows': 'abc', 'linux': '2'},
                    {'windows': '1' * 21, 'linux': '2'},
                    {'windows': 5, 'linux': '6'}):
            with self.subTest(bad=bad), self.assertRaises(EvidenceRejected):
                verified_native_jobs(REPO, BUILD, SOURCE, CURRENT_RUN, bad,
                                     invoke=make_invoke())

    def test_evidence_run_must_be_dispatch_of_build_yml(self):
        with self.assertRaisesRegex(EvidenceRejected, 'evidence_run_invalid:windows'):
            run(evidence_meta={'windows': {'event': 'push'}})
        with self.assertRaisesRegex(EvidenceRejected, 'evidence_run_invalid:windows'):
            run(evidence_meta={'windows': {'path': '.github/workflows/other.yml'}})

    def test_job_log_archive_fallback_preserves_real_environment_line(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from native_release_evidence import _default_invoke,BUILD_RUN_LINE
        failed=SimpleNamespace(returncode=1,stdout='',stderr='endpoint unavailable')
        good=SimpleNamespace(returncode=0,stdout='runtime\tVerify source\t'+TS+'BUILD_RUN: '+BUILD+'\n',stderr='')
        with patch('native_release_evidence.subprocess.run',side_effect=[failed,good]) as run:
            text=_default_invoke(['gh','api','repos/owner/repo/actions/jobs/123/logs'])
        self.assertEqual(set(BUILD_RUN_LINE.findall(text)),{BUILD})
        self.assertEqual(run.call_args_list[1].args[0],['gh','run','view','--repo','owner/repo','--job','123','--log'])

    def test_error_diagnostics_never_expose_redirect_or_credential(self):
        import os
        from unittest.mock import patch
        from types import SimpleNamespace
        from native_release_evidence import _default_invoke
        failed=SimpleNamespace(returncode=1,stdout='',stderr='HTTP 403 https://signed.example/private?token=value ghp_examplecredential token-known-to-env')
        with patch.dict(os.environ,{'GH_TOKEN':'token-known-to-env'}),patch('native_release_evidence.subprocess.run',return_value=failed):
            with self.assertRaises(EvidenceRejected) as ctx:
                _default_invoke(['gh','api','repos/owner/repo/actions/runs/123'])
        text=str(ctx.exception)
        self.assertNotIn('signed.example',text)
        self.assertNotIn('ghp_examplecredential',text)
        self.assertNotIn('token-known-to-env',text)
        self.assertIn('http_403',text)

    def test_workflow_predicates_skip_normal_build_on_evidence_dispatch(self):
        import yaml
        workflow = yaml.safe_load((Path(__file__).resolve().parents[1]
                                   / '.github' / 'workflows' / 'build.yml').read_text())
        trigger=workflow.get('on',workflow.get(True))
        self.assertLessEqual(len(trigger['workflow_dispatch']['inputs']),25)
        jobs = workflow['jobs']
        self.assertIn('publish-from-evidence', jobs)
        skip_markers = ("!startsWith(inputs.publish_tag, '{')",
                        "inputs.runtime_build != ''",
                        "inputs.linux_runtime_build != ''",
                        "inputs.performance_build != ''",
                        "inputs.youtube_native_reuse != ''",
                        "inputs.youtube_muxer_reuse != ''",
                        "inputs.frontend_only",
                        "inputs.youtube_deno_cache_probe",
                        "inputs.youtube_consumer_package",
                        "inputs.youtube_probe_only", "refs/tags")
        for name, job in jobs.items():
            condition = ' '.join(str(job.get('if', '')).split())
            if name == 'publish-from-evidence':
                self.assertIn("startsWith(inputs.publish_tag, '{')", condition)
                continue
            self.assertTrue(any(m in condition for m in skip_markers),
                            (name, condition[:90]))
        for key in ('runtime', 'linux-runtime'):
            condition = ' '.join(str(jobs[key].get('if', '')).split())
            self.assertNotIn('publish_existing_build', condition)


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(NativeEvidenceTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
