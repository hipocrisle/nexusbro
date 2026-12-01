"""Контракт tools/ci_install_linux_deps.py без реального apt/sudo.

Проверяется план и логика выбора зеркала: оба официальных зеркала по
порядку, bounded-бюджеты, install только после полной скачки, чёткий отказ
после двух зеркал, неослабленные подписи, перепись только Ubuntu-URL.
Все subprocess замоканы; на DE1/Home ничего не выполняется.
"""
import io
import json
import pathlib
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'tools'))
import ci_install_linux_deps as m


def scripted_run(codes):
    calls = []

    def run(argv, timeout):
        calls.append((list(argv), timeout))
        code = codes[len(calls) - 1] if len(calls) <= len(codes) else 0
        return code, b'tail-line'
    return calls, run


class PlanTests(unittest.TestCase):
    def test_two_official_mirrors_in_order(self):
        p = m.plan()
        self.assertEqual(p['mirrors'], ['https://azure.archive.ubuntu.com/ubuntu/',
                                        'https://archive.ubuntu.com/ubuntu/'])
        mirrors_in_steps = [s['mirror'] for s in p['steps']]
        self.assertEqual(mirrors_in_steps[:3], [m.MIRRORS[0]] * 3)
        self.assertEqual(mirrors_in_steps[3:], [m.MIRRORS[1]] * 3)

    def test_budgets_within_16_minutes(self):
        p = m.plan()
        self.assertEqual(p['budgets']['update'], 90)
        self.assertEqual(p['budgets']['download'], 180)
        self.assertIn(p['budgets']['install'], (180, 240))
        # Худший реальный сценарий: обе скачки (update+download) провалились
        # по таймауту, затем полный цикл второго зеркала с install; install
        # первого зеркала после успешной скачки — ветка hard-fail без цикла.
        per_mirror = p['budgets']['update'] + p['budgets']['download']
        worst = 2 * per_mirror + p['budgets']['install']
        self.assertEqual(worst, p['budgets']['total_max'])
        self.assertLessEqual(worst, 16 * 60)

    def test_acquire_options_bounded(self):
        for step in m.plan()['steps']:
            argv = step['argv']
            joined = ' '.join(argv)
            self.assertIn('Acquire::Retries=1', joined)
            self.assertIn('Acquire::http::Timeout=12', joined)
            self.assertIn('Acquire::https::Timeout=12', joined)
            self.assertIn('Acquire::http::Pipeline-Depth=0', joined)
            self.assertIn('Acquire::Queue-Mode=access', joined)
            self.assertLessEqual(step['timeout'], 240)

    def test_signatures_never_weakened(self):
        for step in m.plan()['steps']:
            joined = ' '.join(step['argv'])
            for bad in m.FORBIDDEN:
                self.assertNotIn(bad, joined)
            self.assertNotIn('clean', step['argv'])

    def test_phases_and_fixed_packages(self):
        steps = m.plan()['steps'][:3]
        self.assertEqual([s['name'] for s in steps], ['update', 'download', 'install'])
        self.assertIn('--download-only', steps[1]['argv'])
        self.assertNotIn('--no-download', steps[1]['argv'])
        self.assertIn('--no-download', steps[2]['argv'])
        self.assertNotIn('--download-only', steps[2]['argv'])
        for step in steps[1:]:
            for pkg in m.PACKAGES:
                self.assertIn(pkg, step['argv'])

    def test_dry_run_prints_plan_without_preflight(self):
        buf = io.StringIO()
        with mock.patch.object(m, 'preflight', side_effect=AssertionError('no preflight')), \
             mock.patch.object(m.subprocess, 'Popen', side_effect=AssertionError('no subprocess')):
            with redirect_stdout(buf):
                self.assertEqual(m.main(['--dry-run']), 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['mirrors'][0], 'https://azure.archive.ubuntu.com/ubuntu/')

    def test_runtime_mode_exact_package_set(self):
        self.assertEqual(m.RUNTIME_PACKAGES, (
            'libwebkit2gtk-4.1-0', 'libgtk-3-0t64',
            'libayatana-appindicator3-1', 'librsvg2-2', 'xvfb', 'xdotool',
            'xclip', 'libnss3-tools', 'openbox', 'wmctrl', 'x11-utils',
            'dbus-x11', 'libxres1'))
        p = m.plan(runtime=True)
        self.assertEqual(p['mode'], 'runtime')
        self.assertEqual(p['packages'], list(m.RUNTIME_PACKAGES))
        joined = ' '.join(a for s in p['steps'] for a in s['argv'])
        self.assertIn('dbus-x11', joined)
        self.assertNotIn('-dev', joined)
        self.assertNotIn(' rpm', joined)
        self.assertLessEqual(2 * (p['budgets']['update'] + p['budgets']['download'])
                             + p['budgets']['install'], 16 * 60)

    def test_dry_run_runtime_mode(self):
        buf = io.StringIO()
        with mock.patch.object(m.subprocess, 'Popen', side_effect=AssertionError('no subprocess')):
            with redirect_stdout(buf):
                self.assertEqual(m.main(['--dry-run', '--runtime']), 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data['mode'], 'runtime')
        self.assertEqual(data['packages'], list(m.RUNTIME_PACKAGES))


class SourcesRewriteTests(unittest.TestCase):
    SAMPLE = (
        'Types: deb\n'
        'URIs: http://us.archive.ubuntu.com/ubuntu/\n'
        'Suites: noble noble-updates\n'
        'Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n'
        '---\n'
        'Types: deb\n'
        'URIs: http://security.ubuntu.com/ubuntu/\n'
        'Suites: noble-security\n'
        '---\n'
        'Types: deb\n'
        'URIs: https://packages.microsoft.com/repos/edge-stable\n'
        'Suites: stable\n'
        '---\n'
        'Types: deb\n'
        'URIs: https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64/\n'
    )

    def test_only_ubuntu_urls_rewritten(self):
        out = m.rewrite_ubuntu_sources(self.SAMPLE, m.MIRRORS[0])
        self.assertIn('URIs: https://azure.archive.ubuntu.com/ubuntu/\n', out)
        self.assertIn('URIs: https://security.ubuntu.com/ubuntu/\n', out)
        self.assertIn('packages.microsoft.com/repos/edge-stable', out)
        self.assertIn('developer.download.nvidia.com', out)
        self.assertNotIn('us.archive.ubuntu.com', out)
        self.assertIn('Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg', out)

    def test_rewrite_is_idempotent_for_both_mirrors(self):
        once = m.rewrite_ubuntu_sources(self.SAMPLE, m.MIRRORS[0])
        twice = m.rewrite_ubuntu_sources(once, m.MIRRORS[1])
        self.assertIn('URIs: https://archive.ubuntu.com/ubuntu/\n', twice)
        self.assertNotIn('azure.archive.ubuntu.com', twice)


class WriteSourcesTests(unittest.TestCase):
    GHA = {'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Linux'}

    def test_writes_mirrors_and_fixed_security_with_bounded_sudo(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            sources = d / 'ubuntu.sources'
            sources.write_text(SourcesRewriteTests.SAMPLE, encoding='utf-8')
            mirrors = d / 'apt-mirrors.txt'
            mirrors.write_text('https://ru.archive.ubuntu.com/ubuntu/\n')
            security = d / 'apt-security-mirrors.txt'
            security.write_text('https://ru.archive.ubuntu.com/ubuntu/\n')
            tee_calls = []

            def fake_run(argv, **kw):
                tee_calls.append((list(argv), kw))
                return mock.Mock(returncode=0)
            with mock.patch.object(m, 'SOURCES_FILES', (str(sources),)), \
                 mock.patch.object(m, 'APT_MIRRORS_TXT', str(mirrors)), \
                 mock.patch.object(m, 'APT_SECURITY_MIRRORS_TXT', str(security)), \
                 mock.patch.object(m.subprocess, 'run', side_effect=fake_run):
                m.write_sources(m.MIRRORS[0], env=self.GHA)
            writes = {argv[-1]: kw for argv, kw in tee_calls}
            self.assertEqual(set(writes),
                             {str(sources), str(mirrors), str(security)})
            for argv, kw in tee_calls:
                self.assertEqual(argv[:3], ['sudo', '-n', 'tee'])
                self.assertLessEqual(kw['timeout'], 10)
            self.assertEqual(writes[str(mirrors)]['input'],
                             (m.MIRRORS[0] + '\n').encode())
            self.assertEqual(writes[str(security)]['input'],
                             (m.SECURITY_HTTPS + '\n').encode())
            body = writes[str(sources)]['input'].decode()
            self.assertIn('URIs: https://azure.archive.ubuntu.com/ubuntu/', body)
            self.assertIn('URIs: https://security.ubuntu.com/ubuntu/', body)
            self.assertIn('packages.microsoft.com', body)

    def test_refuses_outside_gha_before_any_write(self):
        with mock.patch.object(m.subprocess, 'run',
                               side_effect=AssertionError('write outside GHA')):
            with self.assertRaises(SystemExit):
                m.write_sources(m.MIRRORS[0], env={})


class InstallFlowTests(unittest.TestCase):
    def run_install(self, codes):
        calls, run = scripted_run(codes)
        with mock.patch.object(m, 'write_sources') as ws:
            result = None
            error = None
            try:
                m.install(run=run, log=lambda s: None)
            except SystemExit as e:
                error = e
            result = ws.call_args_list
        return calls, result, error

    def test_first_mirror_success(self):
        calls, ws, error = self.run_install([0, 0, 0])
        self.assertIsNone(error)
        self.assertEqual(len(calls), 3)
        for argv, _ in calls:
            self.assertEqual(argv[:3], ['sudo', '-n', 'apt-get'])
        self.assertEqual(ws[0].args[0], m.MIRRORS[0])

    def test_download_failure_switches_mirror_then_success(self):
        calls, ws, error = self.run_install([0, 100, 0, 0, 0])
        self.assertIsNone(error)
        self.assertEqual(len(calls), 5)
        names = ['update', 'download', 'update', 'download', 'install']
        for (argv, _), name in zip(calls, names):
            if name == 'update':
                self.assertIn('update', argv)
            elif name == 'download':
                self.assertIn('--download-only', argv)
            else:
                self.assertIn('--no-download', argv)
        self.assertEqual([c.args[0] for c in ws], [m.MIRRORS[0], m.MIRRORS[1]])

    def test_no_install_until_full_download_succeeds(self):
        calls, _, error = self.run_install([0, 124, 0, 100])
        self.assertIsNotNone(error)
        for argv, _ in calls:
            self.assertNotIn('--no-download', argv)

    def test_fail_after_both_mirrors_mentions_both(self):
        calls, _, error = self.run_install([100, 100])
        self.assertIsNotNone(error)
        self.assertEqual(len(calls), 2)
        for mirror in m.MIRRORS:
            self.assertIn(mirror, str(error))

    def test_install_failure_is_hard_no_mirror_loop(self):
        calls, ws, error = self.run_install([0, 0, 100])
        self.assertIsNotNone(error)
        self.assertIn('не зеркало', str(error))
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(ws), 1)

    def test_preflight_refuses_outside_gha_without_subprocess(self):
        with mock.patch.object(m.subprocess, 'Popen',
                               side_effect=AssertionError('subprocess on DE1')), \
             mock.patch.object(m.shutil, 'which', return_value='/usr/bin/x'):
            with self.assertRaises(SystemExit):
                m.preflight({})
            with self.assertRaises(SystemExit):
                m.preflight({'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Windows'})
            m.preflight({'GITHUB_ACTIONS': 'true', 'RUNNER_OS': 'Linux'})


if __name__ == '__main__':
    unittest.main()
