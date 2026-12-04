#!/usr/bin/env python3
"""Offline package-byte and Windows sidecar-ownership contract checks."""
import ast
import hashlib
import json
from pathlib import Path
import tempfile
from xray_namespace import prepare

ROOT=Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as temporary:
    folder=Path(temporary);source=folder/'xray.exe';destination=folder/'nexusbro-tunnel.exe'
    data=b'MZ\0owned-test-image\xff\0'*100;source.write_bytes(data)
    proof=prepare(source,destination,folder/'proof.json')
    assert destination.read_bytes()==data and not source.exists()
    assert proof['source_sha256']==proof['packaged_sha256']==hashlib.sha256(data).hexdigest()
    source.write_bytes(data)
    try:prepare(source,folder/'xray-copy.exe',folder/'bad.json')
    except ValueError:pass
    else:raise AssertionError('Generic image output must be rejected')
    assert source.read_bytes()==data,'Rejected namespace must not change source'
resolver=(ROOT/'desktop/src-tauri/src/brauzer.rs').read_text(encoding="utf-8")
resolver=resolver[resolver.index('pub fn najti_xray()'):resolver.index('#[cfg(test)]',resolver.index('pub fn najti_xray()'))]
assert '"nexusbro-tunnel.exe"' in resolver and '"xray.exe"' not in resolver
assert '#[cfg(target_os = "windows")]\n    { None }' in resolver
workflow=(ROOT/'.github/workflows/build.yml').read_text(encoding="utf-8")
assert '--source binaries/xray.exe --destination binaries/nexusbro-tunnel.exe' in workflow
assert '.dev-check/installed/binaries/xray.exe' not in workflow
source=(ROOT/'tests/gui/windows_physical.py').read_text(encoding="utf-8")
assert "matching[0].pid==legacy.pid" in source and "matching[0].info['create_time']==legacy_birth" in source
assert "os.environ.get('GITHUB_ACTIONS')=='true'" in source
assert "'active_super_source':'mapped_owned_CEF_window_and_visible_address'" in source
assert "foreground_native_generation_unchanged" in source and "not u.IsWindowVisible(new_background)" in source
# The real watchdog is exercised once; its 60-second retry bound is not bypassed.
tree=ast.parse(source)
terminations=[node for node in ast.walk(tree) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and node.func.attr=='terminate' and ast.get_source_segment(source,node.func.value)=='children[0]']
assert len(terminations)==1
assert "vpn_page('vpn-after-recovery')" in source
print(json.dumps({'xray_namespace_contract':'PASS','unchanged_image_bytes':True,'windows_no_generic_runtime_fallback':True,'owned_image_kill_scope_checked':True,'single_background_recovery':True,'native_execution':'not_run'}))
