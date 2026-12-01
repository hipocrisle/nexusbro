#!/usr/bin/env python3
"""Bounded Linux CI dependency install with official-mirror fallback.

archive.ubuntu.com дважды подряд глушил скачивание посреди шага (CI
46664549558 и 46671187197, 12-минутный timeout). Этот helper ставит
фиксированный список build-зависимостей через ДВА официальных зеркала:
azure.archive.ubuntu.com (primary) и archive.ubuntu.com (fallback).

Границы безопасности:
- запуск ТОЛЬКО на disposable GHA Ubuntu runner (GITHUB_ACTIONS=true,
  RUNNER_OS=Linux); на DE1/Home — отказ до любого subprocess;
- подписи/доверенные ключи Ubuntu не ослабляются: никаких
  --allow-unauthenticated / --allow-insecure-repositories / trusted=yes /
  --fix-missing / --ignore-missing;
- переписываются только Ubuntu-URL (archive/security) в
  sources.list.d/ubuntu.sources, sources.list и apt-mirrors.txt;
  сторонние репозитории (Microsoft/NVIDIA/…) не трогаются;
- фазы bounded: update -> install --download-only (без dpkg/postinst,
  безопасно убивать по timeout) -> install --no-download из кэша только
  после ПОЛНОСТЬЮ успешной скачки; уже скачанные .deb не удаляются,
  apt сам их валидирует; смена зеркала происходит между фазами, никогда
  посреди dpkg.

Худший бюджет: 2*(90+180)+240 = 780с <= 16 мин (шаг workflow — 18 мин).
--dry-run печатает план JSON без preflight и без единого subprocess.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys

MIRRORS = ('https://azure.archive.ubuntu.com/ubuntu/',
           'https://archive.ubuntu.com/ubuntu/')
SECURITY_HTTPS = 'https://security.ubuntu.com/ubuntu/'

PACKAGES = (
    'libwebkit2gtk-4.1-dev', 'libgtk-3-dev', 'libayatana-appindicator3-dev',
    'librsvg2-dev', 'libssl-dev', 'pkg-config', 'libxcb1-dev', 'patchelf',
    'rpm', 'libarchive-tools', 'cpio', 'xvfb', 'xdotool', 'xclip',
    'x11-utils', 'openbox', 'wmctrl', 'libnss3-tools', 'libxres1',
)

ACQUIRE = (
    '-o', 'Acquire::Retries=1',
    '-o', 'Acquire::http::Timeout=12',
    '-o', 'Acquire::https::Timeout=12',
    '-o', 'Acquire::http::Pipeline-Depth=0',
    '-o', 'Acquire::Queue-Mode=access',
)
UPDATE_TIMEOUT = 90
DOWNLOAD_TIMEOUT = 180
INSTALL_TIMEOUT = 240
TOTAL_BUDGET = 16 * 60

SOURCES_FILES = ('/etc/apt/sources.list.d/ubuntu.sources',
                 '/etc/apt/sources.list')
APT_MIRRORS_TXT = '/etc/apt/apt-mirrors.txt'

ARCHIVE_RE = re.compile(r'https?://(?:[a-z0-9-]+\.)*archive\.ubuntu\.com/ubuntu/?')
SECURITY_RE = re.compile(r'http://security\.ubuntu\.com/ubuntu/?')

FORBIDDEN = ('--allow-unauthenticated', '--allow-insecure-repositories',
             '--allow-downgrades', '--fix-missing', '--ignore-missing',
             'trusted=yes', 'check-valid-until=no')


def rewrite_ubuntu_sources(text, mirror):
    """Только Ubuntu-URL: archive(любой регион/протокол) -> mirror,
    security http -> https. Чужие хосты не затрагиваются."""
    text = ARCHIVE_RE.sub(mirror, text)
    return SECURITY_RE.sub(SECURITY_HTTPS, text)


def steps_for_mirror(mirror):
    return (
        {'name': 'update', 'mirror': mirror, 'timeout': UPDATE_TIMEOUT,
         'argv': ['sudo', 'apt-get', *ACQUIRE, 'update']},
        {'name': 'download', 'mirror': mirror, 'timeout': DOWNLOAD_TIMEOUT,
         'argv': ['sudo', 'apt-get', *ACQUIRE, 'install', '-y',
                  '--no-install-recommends', '--download-only',
                  *PACKAGES]},
        {'name': 'install', 'mirror': mirror, 'timeout': INSTALL_TIMEOUT,
         'argv': ['sudo', 'apt-get', *ACQUIRE, 'install', '-y',
                  '--no-install-recommends', '--no-download',
                  *PACKAGES]},
    )


def plan():
    return {
        'mirrors': list(MIRRORS),
        'security_mirror': SECURITY_HTTPS,
        'packages': list(PACKAGES),
        'steps': [step for mirror in MIRRORS for step in steps_for_mirror(mirror)],
        'budgets': {'update': UPDATE_TIMEOUT, 'download': DOWNLOAD_TIMEOUT,
                    'install': INSTALL_TIMEOUT, 'total_max': 2 * (UPDATE_TIMEOUT + DOWNLOAD_TIMEOUT) + INSTALL_TIMEOUT},
        'total_budget': TOTAL_BUDGET,
    }


def preflight(env):
    if env.get('GITHUB_ACTIONS') != 'true' or env.get('RUNNER_OS') != 'Linux':
        raise SystemExit('ci_install_linux_deps: отказ — только disposable '
                         'GHA Ubuntu runner (GITHUB_ACTIONS=true, RUNNER_OS=Linux)')
    if shutil.which('apt-get') is None or shutil.which('sudo') is None:
        raise SystemExit('ci_install_linux_deps: apt-get/sudo не найдены')


def write_sources(mirror):
    for path in SOURCES_FILES:
        try:
            with open(path, encoding='utf-8') as fh:
                original = fh.read()
        except OSError:
            continue
        updated = rewrite_ubuntu_sources(original, mirror)
        if updated != original:
            subprocess.run(['sudo', 'tee', path], input=updated.encode(),
                           check=True, stdout=subprocess.DEVNULL)
    if os.path.exists(APT_MIRRORS_TXT):
        subprocess.run(['sudo', 'tee', APT_MIRRORS_TXT],
                       input=(mirror + '\n').encode(), check=True,
                       stdout=subprocess.DEVNULL)


def run_command(argv, timeout):
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, (out or b'')[-4000:]
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate()
        return 124, (out or b'')[-4000:]


def install(run=run_command, log=lambda s: print(s, flush=True)):
    """update -> download-only -> install --no-download по каждому зеркалу.
    Сбой update/download переключает зеркало; сбой install после полной
    скачки — это dpkg-проблема, зеркало не поможет: чёткий отказ."""
    for mirror in MIRRORS:
        steps = steps_for_mirror(mirror)
        log(f'ci-linux-deps: зеркало {mirror}')
        write_sources(mirror)
        failed = None
        for step in steps:
            code, out = run(step['argv'], step['timeout'])
            if code != 0:
                failed = (step, code, out)
                break
            log(f"ci-linux-deps: {step['name']} ok ({mirror})")
        if failed is None:
            log('ci-linux-deps: зависимости установлены')
            return
        step, code, out = failed
        tail = out.decode('utf-8', 'replace').strip().splitlines()[-3:]
        if step['name'] == 'install':
            raise SystemExit('ci_install_linux_deps: install из полного кэша '
                             f"провалился (код {code}) — это не зеркало: {' | '.join(tail)}")
        log(f"ci-linux-deps: {step['name']} провалился (код {code}) на {mirror}: "
            f"{' | '.join(tail)}")
    raise SystemExit('ci_install_linux_deps: оба официальных зеркала '
                     f'недоступны: {", ".join(MIRRORS)}')


def main(argv):
    if '--dry-run' in argv:
        print(json.dumps(plan(), ensure_ascii=False, indent=1))
        return 0
    for arg in argv:
        if arg != '--dry-run':
            raise SystemExit(f'ci_install_linux_deps: неизвестный аргумент {arg}')
    preflight(os.environ)
    install()
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
