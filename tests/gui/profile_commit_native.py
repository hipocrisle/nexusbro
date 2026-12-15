"""Real desktop commands, disposable profiles only. Never kill a user browser."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import tempfile

from security_native import Device, call, require, super_record
from tab_routes import WindowsDevice


def ids(client, cmd):
    return [row['id'] for row in call(client, cmd)]


def run(exe, cef, root):
    device = WindowsDevice(root, exe, cef) if sys.platform == 'win32' else Device('commit', root, exe, cef)
    saved, opened = (device.data/name for name in ('sohranennye.json', 'vkladki.json'))
    name = 'commit-source'
    first = super_record(name, 'Source', 'about:blank')
    other = super_record('commit-other', 'Other', 'about:blank')
    opened.write_text(json.dumps([first, other]), encoding='utf-8')
    saved.write_text(json.dumps([other]), encoding='utf-8')
    original = opened.read_bytes()
    marker = device.data/'profili'/name/'owned-test.txt'
    marker.parent.mkdir(parents=True)
    marker.write_bytes(b'keep')
    try:
        client = device.start()
        require(name in ids(client,'spisok'), 'Missing initial owner')
        valid = saved.read_bytes()
        saved.write_bytes(b'[{"invalid":')
        for cmd, args in [('sohranit_vkladku', {}), ('zakryt', {'sohranit': True})]:
            call(client, cmd, error=True, id=name, **args)
            require(saved.read_bytes()==b'[{"invalid":' and opened.read_bytes()==original,
                    'Corrupt saved list was overwritten or owner lost')
            require(name in ids(client,'spisok'), 'Rejected operation removed live owner')
        saved.write_bytes(valid)
        # Prevent the second commit on both OSes, including privileged CI users.
        opened.rename(device.data/'held.json')
        opened.mkdir()
        call(client,'zakryt',id=name,sohranit=True,error=True)
        require(name in ids(client,'spisok') and name in ids(client,'sohranennye'),
                'Missing recovery reference after second commit failed')
        opened.rmdir()
        (device.data/'held.json').rename(opened)
        call(client,'zakryt',id=name,sohranit=True)
        require(name not in ids(client,'spisok'), 'Saved owner remained open')
        # Force termination only after the commit has returned. No graceful shutdown.
        device.client.close()
        device.client = None
        require(device.app.poll() is None, 'Test application exited early')
        if sys.platform == 'win32':
            device.app.kill()
        else:
            require(os.getpgid(device.app.pid)==device.app.pid, 'Unexpected test process group')
            os.killpg(device.app.pid, signal.SIGKILL)
        require(device.app.wait(timeout=10)!=0, 'Expected abrupt exit')
        device.app = None
        device.stop_app()
        client = device.start()
        require(ids(client,'spisok')==['commit-other'], 'Unexpected reopened owner')
        require(sorted(ids(client,'sohranennye'))==['commit-other',name], 'Missing or duplicate saved profile')
        require(marker.read_bytes()==b'keep', 'Profile lost across restart')
        print('Profile commit failures, retry and abrupt restart passed')
    finally:
        device.close()


if __name__ == '__main__':
    require(os.environ.get('GITHUB_ACTIONS')=='true','Disposable CI runner required')
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe',required=True)
    parser.add_argument('--cef',required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='nb-commit-',ignore_cleanup_errors=True) as tmp:
        run(Path(args.exe).resolve(), Path(args.cef).resolve(), Path(tmp))
