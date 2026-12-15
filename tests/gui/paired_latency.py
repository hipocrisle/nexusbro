"""Run an ABBA comparison from the same runner with separate fresh profiles."""
import hashlib
from pathlib import Path
import subprocess
import sys

REFERENCE = '336a53beada2d8bfb1d165df525f5caff63d2836'
DIGEST = {
    'win32': '7dcacb8803849832b5d56639c8bf0ec5bb396655d5bb6c993ee6b3ea451d62ee',
    'linux': 'c747c53b8f99bf3f27e4533cdab27dc930a4977938c02ff12c4c505ab4b0bbfe',
}


def reference_args(args):
    windows = sys.platform == 'win32'
    archive, = Path('.dev-check/latency-control').rglob('*.exe' if windows else '*.deb')
    with archive.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != DIGEST[sys.platform]:
            raise ValueError('Control does not match the reviewed native package')
    target = Path('.dev-check/latency-installed')
    if windows:
        subprocess.run(['7z','x','-y',str(archive),'-o'+str(target)],check=True,timeout=120)
    else:
        subprocess.run(['dpkg-deb','-x',str(archive),str(target)],check=True,timeout=120)
    control = args.copy()
    for flag, value in {
        '--source': REFERENCE, '--build-run': '49288180759',
        '--package-sha256': DIGEST[sys.platform],
        '--exe': target / ('nexusbro.exe' if windows else 'usr/bin/nexusbro'),
        '--cef': target if windows else target / 'usr/lib/NexusBro',
    }.items():
        control[control.index(flag)+1] = str(value)
    return control


if __name__ == '__main__':
    candidate = sys.argv[1:]
    if '--latency' not in candidate or '--diagnostic-pilot' not in candidate:
        raise ValueError('Only native latency diagnostics can be paired')
    reference = reference_args(candidate)
    for index, variant in enumerate((reference,candidate,candidate,reference)):
        args = variant.copy()
        args[args.index('--out')+1] = '.dev-check/resource-soak/pair-' + str(index)
        subprocess.run([sys.executable,'tests/gui/resource_soak.py',*args],check=True,timeout=180)
