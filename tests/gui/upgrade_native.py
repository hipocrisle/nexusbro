"""Install two signed packages in order on disposable hosted CI runners only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from security_native import Device, call, require, settings, super_record
from tab_routes import WindowsDevice

WINDOWS = sys.platform == 'win32'


def package(folder, version):
    suffix = '.exe' if WINDOWS else '.deb'
    files = list(Path(folder).rglob('*' + suffix))
    require(len(files) == 1 and version in files[0].name, 'Unexpected installer')
    path = files[0].resolve()
    # Check against the same pinned key used by the desktop updater.
    config = json.loads(Path('desktop/src-tauri/tauri.conf.json').read_text(encoding='utf-8'))
    decode = base64.b64decode
    key = decode(decode(config['plugins']['updater']['pubkey']).splitlines()[1])
    lines = decode(Path(str(path)+'.sig').read_text().strip()).splitlines()
    signature = decode(lines[1])
    require(signature[:2] == b'ED' and signature[2:10] == key[2:10], 'Incorrect signing key')
    verifier = Ed25519PublicKey.from_public_bytes(key[10:])
    with path.open('rb') as stream:
        verifier.verify(signature[10:], hashlib.file_digest(stream, 'blake2b').digest())
    verifier.verify(decode(lines[3]), signature[10:] + lines[2].removeprefix(b'trusted comment: '))
    return path


def run(root):
    current = json.loads(Path('desktop/package.json').read_text())['version']
    previous = os.environ['NEXUSBRO_UPGRADE_FROM']
    old = package('previous', previous)
    new = package('candidate', current)
    if WINDOWS:
        destination = root / 'installed'
        device = WindowsDevice(root, destination/'nexusbro.exe', destination)
    else:
        device = Device('upgrade', root, Path('/usr/bin/nexusbro'), Path('/usr/lib/NexusBro'))
    record = super_record('upgrade-owner', 'Проверка', 'about:blank')
    (device.data/'vkladki.json').write_text(json.dumps([record]))
    (device.data/'nastrojki.json').write_text(json.dumps(settings('grafit','upgrade-route')))
    url = 'https://upgrade.fixture.invalid/'
    marker = device.data/'profili'/record['id']/'upgrade.txt'
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b'preserve')
    try:
        for path, version in [(old, previous), (new, current)]:
            if WINDOWS:
                subprocess.run([str(path), '/S', '/D='+str(destination)], check=True, timeout=180)
            else:
                subprocess.run(['sudo','apt-get','install','-y',str(path)], check=True, timeout=240)
            client = device.start()
            require(call(client,'plugin:app|version') == version, 'Unexpected running version')
            if path == old:
                call(client,'zakladki_sohranit',adres=url,nazvanie='Проверка',papka='')
                call(client,'zakryt',id=record['id'],sohranit=True)
            saved = call(client,'sohranennye')
            require([item['id'] for item in saved]==[record['id']], 'Missing or duplicate saved Super')
            require(saved[0]['nazvanie']==record['nazvanie'], 'Changed Super name')
            books = call(client,'biblioteka_spisok',razdel='zakladki')
            require(sum(item['adres']==url for item in books)==1, 'Lost or duplicated bookmark')
            cfg = call(client,'nastrojki_poluchit')
            require(cfg['tema']=='grafit' and cfg['vyhody'][0]['id']=='upgrade-route', 'Changed settings')
            require(marker.read_bytes()==b'preserve', 'Missing profile marker')
            device.stop_app()
            print('Installed profile verified', version, flush=True)
    finally:
        device.close()


if __name__ == '__main__':
    require(os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('RUNNER_ENVIRONMENT')=='github-hosted',
            'Requires a disposable GitHub-hosted runner')
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        run(Path(tmp).resolve())
