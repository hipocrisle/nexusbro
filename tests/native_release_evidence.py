#!/usr/bin/env python3
"""Bounded reuse of ALREADY-verified native acceptance jobs for a
publisher-only run. Verified provenance, never invented success:

- evidence runs: same repo, workflow_dispatch of build.yml, completed
  (overall failure allowed — only the target JOB must be success);
- target job (runtime / Native Linux from existing matching binary) is
  exactly one, completed+success, with its real steps preserved;
- producer binding comes from the trusted job LOG (BUILD_RUN: <id> of the
  source verification step), never from branch names or hand summaries;
- desktop/ is byte-identical source -> evidence_head and evidence_head ->
  current HEAD; non-desktop changes since evidence are limited to
  publication-only files (plus Windows-only physical/memory drivers and the
  their source-contract tests for the Linux evidence only);
- the native job recipe block in .github/workflows/build.yml is byte-equal
  between the evidence head and the current head.

Producer path: when a platform's evidence run IS the producer build itself
(request id == BUILD_RUN), the actual matrix build job is accepted instead
of a reuse job — but only with the exact matrix job name, head_sha equal to
the accepted source, workflow_dispatch event, every mandatory native step of
that platform completed+success (never skipped or missing), the 'build' job
recipe block byte-unchanged since, and the same publication-only change
allowlist since the source. No BUILD_RUN log line is demanded or invented
for this path: the binding is the producer run identity plus the exact
source. Returned producer entries carry 'producer_build': True and are
already step-validated against PRODUCER_REQUIRED; the caller must not
re-validate them against the reuse-shaped NATIVE_REQUIRED table.

Platform-scoped test surface: for WINDOWS evidence only, a diff since the
evidence head may additionally contain the two exclusively-Linux x11 focus
test files (proven Windows-unreachable by the import-surface test) and
tests/gui/tab_routes.py when its Windows-executable AST is byte-identical
between the evidence head and the current head (only exact
`sys.platform ==/!= '<const>'` branches are collapsed; any parse failure or
other difference refuses). Linux evidence never gets this allowance - its
own test surface must be unchanged.

The caller runs its own validate_native_jobs() over the returned reuse
jobs. Only small metadata/job logs are fetched; packages are never
downloaded here (the signature publisher still downloads and verifies them
in CI).
"""
import ast
import json
import os
import re
import subprocess

JOB_NAMES = {'windows': 'runtime',
             'linux': 'Native Linux from existing matching binary'}
RECIPE_KEYS = {'windows': 'runtime', 'linux': 'linux-runtime'}
PRODUCER_JOB_NAMES = {
    'windows': 'build (windows-latest, x86_64-pc-windows-msvc, nexusbro-windows)',
    'linux': 'build (ubuntu-24.04, x86_64-unknown-linux-gnu, nexusbro-linux)',
}
# Mandatory native acceptance steps of the full producer build job, exactly
# as named in build.yml. Compile-only, upload or diagnostic steps are never
# listed; a missing, skipped or failed mandatory step rejects the evidence.
PRODUCER_REQUIRED = {
    'windows': (
        'Native first-script timezone isolation before long GUI acceptance',
        'Native original-request popup Window and Tab acceptance',
        'Собрать',
        'Verify real backup crypto and rollback filesystem',
        'Verify every packaged YouTube helper and notice before execution',
        'Prepare existing Windows installation for independent native tests',
        'Real native prepare-update drains engines while parent remains alive',
        'Real native controlled dual-WebM playback and per-context routing',
        'Real native video save, route, cancellation and no-overwrite acceptance',
        'Native quality subtitles and real fullscreen acceptance',
        'Native real resume service and Super isolation acceptance',
        'Проверить отрисовку Windows на экране',
        'Native cookie escrow shutdown and restore prerequisite (Windows)',
        'Native Windows saved-download open and folder actions',
        'Native Windows page save and offline MHTML reopen',
        'Native Windows per-tab routes and trusted HTTPS',
        'Actual whole-Super sleep, guarded media, isolated profiles and wake (Windows)',
        'Late response session cookie survives final snapshot (Windows)',
        'Verify real background lifecycle and restored native input',
        'Verify actual tab unloading, media protection and private memory recovery',
        'Native search task metrics and network retry',
        'Проверить содержимое установщика Windows',
    ),
    'linux': (
        'Native first-script timezone isolation before long GUI acceptance',
        'Native original-request popup Window and Tab acceptance',
        'Собрать',
        'Verify real backup crypto and rollback filesystem',
        'Verify every packaged YouTube helper and notice before execution',
        'Extract packaged Linux applications for helper and native acceptance',
        'Verify backend artifact',
        'Real native prepare-update drains engines while parent remains alive',
        'Real native controlled dual-WebM playback and per-context routing',
        'Real native video save, route, cancellation and no-overwrite acceptance',
        'Native quality subtitles and real fullscreen acceptance',
        'Native real resume service and Super isolation acceptance',
        'Проверить списки и подписки в интерфейсе',
        'Проверить CEF и окна Linux под Xvfb',
        'Native per-tab routes, isolated profiles and trusted HTTPS',
        'Actual whole-Super sleep, guarded media, isolated profiles and wake (Linux)',
        'Late response session cookie survives final snapshot (Linux)',
        'Native encrypted vault, CEF credentials and two-device sync',
        'Native cookie escrow shutdown and restore prerequisite (Linux)',
        'Native downloads library status and saved-file actions',
        'Native page save and offline MHTML reopen',
        'Native crash recovery and guarded history undo',
        'Native search task metrics and network retry',
    ),
}
PRODUCER_RECIPE_KEY = 'build'
PUBLICATION_ONLY = frozenset({
    'tests/prepare_release_draft.py',
    'tests/prepare_release_draft_test.py',
    'tests/publish_tested_release.py',
    'tests/native_release_evidence.py',
    'tests/native_release_evidence_test.py',
})
PUBLICATION_ONLY_PREFIXES = ('docs/verification/',)
# Release notes are publication metadata, never app/test surface: only the
# exact docs/RELEASE-X.Y.Z.md name qualifies, nothing else under docs/.
RELEASE_NOTES = re.compile(r'docs/RELEASE-[0-9]+\.[0-9]+\.[0-9]+\.md')
# Exclusively-Linux test files: the x11 focus helper is imported only from
# Windows-unreachable branches (the import-surface test in
# native_release_evidence_test.py pins every site), so their diffs can never
# change Windows native behavior. Windows evidence may ignore exactly these.
LINUX_ONLY_TEST_FILES = frozenset({
    'tests/gui/x11_owned_cef_focus.py',
    'tests/x11_owned_cef_focus_test.py',
})
# The shared route driver runs on both platforms. A diff is acceptable for
# Windows evidence only when the Windows-executable AST is unchanged, i.e.
# the edit lives entirely inside branches that cannot execute on Windows.
SHARED_PLATFORM_TEST = 'tests/gui/tab_routes.py'


def _platform_verdict(test, platform='win32'):
    """Truth of an exact `sys.platform ==/!= '<const>'` comparison (either
    operand order) on the given platform; None for any other expression."""
    def is_sys_platform(node):
        return (isinstance(node, ast.Attribute) and node.attr == 'platform'
                and isinstance(node.value, ast.Name) and node.value.id == 'sys')
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1
            and len(test.comparators) == 1):
        return None
    left, op, right = test.left, test.ops[0], test.comparators[0]
    if not isinstance(op, (ast.Eq, ast.NotEq)):
        return None
    if is_sys_platform(left) and isinstance(right, ast.Constant) \
            and isinstance(right.value, str):
        value = right.value
    elif is_sys_platform(right) and isinstance(left, ast.Constant) \
            and isinstance(left.value, str):
        value = left.value
    else:
        return None
    return (platform == value) if isinstance(op, ast.Eq) else (platform != value)


class _PlatformView(ast.NodeTransformer):
    """Collapse every recognizable platform `if` to the branch that executes
    on the target platform; every other statement is preserved unchanged."""

    def __init__(self, platform):
        self.platform = platform

    def visit_If(self, node):
        self.generic_visit(node)
        verdict = _platform_verdict(node.test, self.platform)
        if verdict is True:
            return node.body
        if verdict is False:
            return node.orelse
        return node


def windows_ast_equivalent(before, after):
    """True only when both sources parse and their Windows-executable ASTs
    are identical. Any parse failure or any non-platform difference is
    False and the strict refusal applies - never a fallback."""
    try:
        one = ast.dump(_PlatformView('win32').visit(ast.parse(before)))
        two = ast.dump(_PlatformView('win32').visit(ast.parse(after)))
    except (SyntaxError, ValueError):
        return False
    return one == two


def _change_allowed(invoke, platform, path, evidence_head, current_head):
    if _allowed_change(path, platform):
        return True
    if platform != 'windows':
        # Linux evidence stays strictly bound: its own test surface,
        # including the x11 helper and the shared route driver, must be
        # unchanged after the evidence head.
        return False
    if path in LINUX_ONLY_TEST_FILES:
        return True
    if path == SHARED_PLATFORM_TEST:
        before = invoke(['git', 'show', f'{evidence_head}:{path}'])
        after = invoke(['git', 'show', f'{current_head}:{path}'])
        return windows_ast_equivalent(before, after)
    return False
# These drivers and their companion source-contract test are Windows-only.
# None is executed by the Linux native suites; no Linux driver is waived.
LINUX_EXTRA_IGNORE = frozenset({
    'tests/gui/windows_physical.py', 'tests/recovery_focus_receipt_test.py',
    'tests/gui/memory_windows.py', 'tests/memory_input_target_test.py',
})
RUN_ID = re.compile(r'^[1-9][0-9]{0,19}$')
SHA = re.compile(r'^[0-9a-f]{40}$')
REPO_NAME = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
WORKFLOW_PATH = '.github/workflows/build.yml'
# Anchored whole log lines with an optional ISO timestamp prefix, exactly as
# the runner prints env lines; never an arbitrary substring match.
ENV_PREFIX = r'(?:\d{4}-\d{2}-\d{2}T[0-9:.]+Z[ \t]+)?[ \t]*'
BUILD_RUN_LINE = re.compile(
    r'(?m)^' + ENV_PREFIX + r'BUILD_RUN: ([1-9][0-9]{0,19})[ \t]*\r?$')
LINUX_REQUEST_LINE = re.compile(
    r'(?m)^' + ENV_PREFIX + r'REQUEST: ([^\r\n]+)[ \t]*\r?$')


class EvidenceRejected(ValueError):
    pass


def _default_invoke(command):
    result = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if result.returncode != 0 and command[:2]==['gh','api']:
        match=re.fullmatch(r'repos/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/actions/jobs/([0-9]+)/logs',command[-1])
        if match:
            # gh run view can retrieve the run-log archive when the direct
            # per-job redirect endpoint is unavailable to the CI token.
            fallback=subprocess.run(['gh','run','view','--repo',match[1],'--job',match[2],'--log'],capture_output=True,text=True,timeout=180)
            if fallback.returncode==0:
                return '\n'.join(line.split('\t',2)[-1] for line in fallback.stdout.splitlines())
            result=fallback
    if result.returncode != 0:
        # Fixed facts only: gh stderr can contain signed redirect URLs.
        status=re.search(r'HTTP[ \t]+([0-9]{3})',result.stderr or '')
        reason='http_'+status.group(1) if status else 'unclassified'
        if 'Resource not accessible by integration' in (result.stderr or ''):reason+=':integration_scope'
        if 'Must have admin rights' in (result.stderr or ''):reason+=':admin_required'
        operation='job_logs' if command[-1].endswith('/logs') else command[0]
        detail=result.stderr or ''
        for key in ('GH_TOKEN','GITHUB_TOKEN'):
            secret=os.environ.get(key,'')
            if secret:detail=detail.replace(secret,'<credential>')
        detail=re.sub(r'https?://\S+','<url>',detail)
        detail=re.sub(r'\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)','<credential>',detail)
        detail=' '.join(detail.split())[:240]
        raise EvidenceRejected('evidence_command_failed:'+operation+':'+reason+':'+detail)
    return result.stdout


def _api(invoke, repo, path):
    return json.loads(invoke(['gh', 'api', f'repos/{repo}/{path}']))


def _run_meta(invoke, repo, run_id, code):
    meta = _api(invoke, repo, f'actions/runs/{run_id}')
    if (not isinstance(meta, dict)
            or str(meta.get('path', '')) != WORKFLOW_PATH
            or meta.get('repository', {}).get('full_name') != repo):
        raise EvidenceRejected(code)
    return meta


def _fetch(invoke, sha):
    invoke(['git', 'fetch', '--no-tags', 'origin', sha])


def _validate_request(request):
    if not isinstance(request, dict) or set(request) != {'windows', 'linux'}:
        raise EvidenceRejected('native_evidence_request_invalid')
    for value in request.values():
        if not isinstance(value, str) or not RUN_ID.fullmatch(value):
            raise EvidenceRejected('native_evidence_run_id_invalid')
    # The SAME run may legitimately carry both acceptance jobs (a combined
    # run); job-name uniqueness below still forbids any ambiguity.
    return request


def _recipe_block(text, key):
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line == f'  {key}:':
            start = index
            break
    if start is None:
        raise EvidenceRejected('recipe_missing:' + key)
    block = [lines[start]]
    for line in lines[start + 1:]:
        if re.match(r'^  [a-z0-9_-]+:', line):
            break
        block.append(line)
    return '\n'.join(block).rstrip()


def _allowed_change(path, platform):
    allowed = set(PUBLICATION_ONLY)
    if platform == 'linux':
        allowed |= LINUX_EXTRA_IGNORE
    return (path in allowed
            or any(path.startswith(p) for p in PUBLICATION_ONLY_PREFIXES)
            or RELEASE_NOTES.fullmatch(path) is not None
            or path == '.github/workflows/build.yml')


def _producer_evidence(invoke, repo, build, source, producer, current_head,
                       current_recipe_text, platform):
    """Accept the actual producer build job as native evidence. The binding
    is the producer run identity (request id == BUILD_RUN, head_sha ==
    source, official repo/workflow/dispatch) plus the exact matrix job name
    and its real, fully successful mandatory native steps; no BUILD_RUN log
    line is demanded or invented because the producer does not emit one."""
    if producer.get('event') != 'workflow_dispatch':
        raise EvidenceRejected('producer_mismatch')
    jobs = _api(invoke,
                repo, f'actions/runs/{build}/jobs?filter=latest&per_page=100')
    if jobs.get('total_count', 101) > 100:
        raise EvidenceRejected('evidence_jobs_incomplete')
    name = PRODUCER_JOB_NAMES[platform]
    matches = [j for j in jobs.get('jobs', []) if j.get('name') == name]
    if len(matches) != 1:
        raise EvidenceRejected('evidence_job_ambiguous:' + platform)
    job = matches[0]
    if job.get('status') != 'completed' or job.get('conclusion') != 'success':
        raise EvidenceRejected('evidence_job_not_success:' + platform)
    steps = job.get('steps')
    if not isinstance(steps, list) or not steps:
        raise EvidenceRejected('evidence_steps_missing:' + platform)
    for index, title in enumerate(PRODUCER_REQUIRED[platform]):
        found = [s for s in steps if s.get('name') == title]
        if (len(found) != 1 or found[0].get('status') != 'completed'
                or found[0].get('conclusion') != 'success'):
            raise EvidenceRejected(
                'producer_native_step_missing:' + platform + ':' + str(index))
    evidence_recipe = _recipe_block(
        invoke(['git', 'show', f'{source}:{WORKFLOW_PATH}']),
        PRODUCER_RECIPE_KEY)
    if evidence_recipe != _recipe_block(current_recipe_text,
                                        PRODUCER_RECIPE_KEY):
        raise EvidenceRejected('native_recipe_changed:' + platform)
    changed = invoke(['git', 'diff', '--name-only',
                      f'{source}..{current_head}'])
    for path in (line.strip() for line in changed.splitlines()):
        if path and not _change_allowed(invoke, platform, path, source,
                                        current_head):
            raise EvidenceRejected(
                'unexpected_change_since_evidence:' + platform + ':' + path)
    return {'name': name, 'status': 'completed', 'conclusion': 'success',
            'steps': steps, 'evidence_run': build, 'evidence_head': source,
            'producer_build': True}


def verified_native_jobs(repo, build, source, current_run, request, invoke=None):
    invoke = invoke or _default_invoke
    if not (isinstance(repo, str) and REPO_NAME.fullmatch(repo)):
        raise EvidenceRejected('repo_invalid')
    if not (isinstance(build, str) and RUN_ID.fullmatch(build)):
        raise EvidenceRejected('build_invalid')
    if not (isinstance(source, str) and SHA.fullmatch(source)):
        raise EvidenceRejected('source_invalid')
    if not (isinstance(current_run, str) and RUN_ID.fullmatch(current_run)):
        raise EvidenceRejected('current_run_invalid')
    request = _validate_request(request)
    current_head = invoke(['git', 'rev-parse', 'HEAD']).strip()
    if not SHA.fullmatch(current_head):
        raise EvidenceRejected('current_head_invalid')
    current_meta = _run_meta(invoke, repo, current_run, 'current_run_invalid')
    if (current_meta.get('event') != 'workflow_dispatch'
            or current_meta.get('head_sha') != current_head):
        raise EvidenceRejected('current_run_invalid')
    producer = _run_meta(invoke, repo, build, 'producer_mismatch')
    if producer.get('status') != 'completed' or producer.get('head_sha') != source:
        raise EvidenceRejected('producer_mismatch')
    _fetch(invoke, source)
    current_recipe_text = invoke(
        ['git', 'show', f'{current_head}:{WORKFLOW_PATH}'])
    normalized = []
    for platform in ('windows', 'linux'):
        run_id = request[platform]
        if run_id == build:
            normalized.append(_producer_evidence(
                invoke, repo, build, source, producer, current_head,
                current_recipe_text, platform))
            continue
        meta = _run_meta(invoke, repo, run_id,
                         'evidence_run_invalid:' + platform)
        if (meta.get('status') != 'completed'
                or meta.get('event') != 'workflow_dispatch'):
            raise EvidenceRejected('evidence_run_invalid:' + platform)
        evidence_head = meta.get('head_sha')
        if not (isinstance(evidence_head, str) and SHA.fullmatch(evidence_head)):
            raise EvidenceRejected('evidence_head_invalid')
        jobs = _api(invoke,
                    repo, f'actions/runs/{run_id}/jobs?filter=latest&per_page=100')
        if jobs.get('total_count', 101) > 100:
            raise EvidenceRejected('evidence_jobs_incomplete')
        name = JOB_NAMES[platform]
        matches = [j for j in jobs.get('jobs', []) if j.get('name') == name]
        if len(matches) != 1:
            raise EvidenceRejected('evidence_job_ambiguous:' + platform)
        job = matches[0]
        if job.get('status') != 'completed' or job.get('conclusion') != 'success':
            raise EvidenceRejected('evidence_job_not_success:' + platform)
        if not isinstance(job.get('steps'), list) or not job['steps']:
            raise EvidenceRejected('evidence_steps_missing:' + platform)
        log = invoke(
            ['gh', 'api', f'repos/{repo}/actions/jobs/{job["id"]}/logs'])
        if set(BUILD_RUN_LINE.findall(log)) != {build}:
            raise EvidenceRejected('evidence_producer_binding:' + platform)
        if platform == 'linux' and {value.strip() for value in LINUX_REQUEST_LINE.findall(log)} != {build}:
            # A diagnostic/partial reuse request (JSON REQUEST) can pass all
            # of its own steps while skipping routes; only the plain full
            # native request line is acceptable evidence.
            raise EvidenceRejected('evidence_linux_request_not_full')
        _fetch(invoke, evidence_head)
        if invoke(['git', 'diff', '--name-only',
                   f'{source}..{evidence_head}', '--', 'desktop/']).strip():
            raise EvidenceRejected('desktop_changed_before_evidence:' + platform)
        changed = invoke(
            ['git', 'diff', '--name-only', f'{evidence_head}..{current_head}'])
        for path in (line.strip() for line in changed.splitlines()):
            if path and not _change_allowed(invoke, platform, path,
                                            evidence_head, current_head):
                raise EvidenceRejected(
                    'unexpected_change_since_evidence:' + platform + ':' + path)
        evidence_recipe = _recipe_block(
            invoke(['git', 'show',
                    f'{evidence_head}:.github/workflows/build.yml']),
            RECIPE_KEYS[platform])
        if evidence_recipe != _recipe_block(current_recipe_text,
                                            RECIPE_KEYS[platform]):
            raise EvidenceRejected('native_recipe_changed:' + platform)
        normalized.append({'name': name, 'status': 'completed',
                           'conclusion': 'success', 'steps': job['steps'],
                           'evidence_run': run_id,
                           'evidence_head': evidence_head})
    return normalized
