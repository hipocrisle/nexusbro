#!/usr/bin/env python3
"""Offline contract tests for the recovery-lock focus receipt (no GUI).

Extracts the pure recovery_focus_role via ast (the module itself runs argparse
at import and is Windows-only), verifies classification and privacy, and
checks native readiness prerequisites and AST wiring: one chord outside loops,
mandatory real lock UI, scoped read-only L observer, and sanitized receipts.
"""
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / 'tests/gui/windows_physical.py').read_text(encoding='utf-8')


def load_role():
    tree = ast.parse(SRC)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == 'recovery_focus_role':
            namespace = {}
            exec(compile(ast.Module(body=[node], type_ignores=[]), '<role>', 'exec'), namespace)
            return namespace['recovery_focus_role']
    raise AssertionError('recovery_focus_role not found')


def main():
    role = load_role()
    checks = {}

    # Классификация
    checks['none_without_focus'] = role(0, 10, {10, 11}, '', []) == 'none'
    checks['shell_main_process'] = role(10, 10, {10, 11}, 'nexusbro.exe', ['nexusbro.exe']) == 'shell'
    checks['webkit_webview_child'] = role(11, 10, {10, 11}, 'msedgewebview2.exe', ['msedgewebview2.exe']) == 'webkit'
    checks['cef_renderer'] = role(12, 10, {10, 12}, 'nexusbro.exe', ['nexusbro.exe', '--type=renderer']) == 'cef'
    checks['foreign_process'] = role(99, 10, {10, 11}, 'notepad.exe', ['notepad.exe']) == 'foreign'
    checks['family_nonrenderer_is_shell'] = role(13, 10, {10, 13}, 'crashpad.exe', ['crashpad.exe']) == 'shell'

    # Приватность: функция возвращает только строку-роль из allowlist
    allowed = {'webkit', 'cef', 'shell', 'none', 'foreign'}
    checks['role_allowlist'] = all(role(pid, 10, {10, 11, 12}, name, cmd) in allowed for pid, name, cmd in
                                   [(0, '', []), (10, 'nexusbro.exe', []), (11, 'msedgewebview2.exe', []),
                                    (12, 'nexusbro.exe', ['--type=gpu']), (99, 'x.exe', [])])

    # Bounded readiness sampling may loop; the actual chord must never do so.
    tree=ast.parse(SRC)
    lock_fn=next(node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name=='recovery_lock')
    is_chord=lambda node: isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name) and node.func.value.id=='gui' and node.func.attr=='hotkey' and [arg.value if isinstance(arg,ast.Constant) else None for arg in node.args]==['ctrl','shift','l']
    chords=[node for node in ast.walk(lock_fn) if is_chord(node)]
    loops=[node for node in ast.walk(lock_fn) if isinstance(node,(ast.For,ast.While,ast.AsyncFor))]
    checks['single_shortcut']=len(chords)==1
    checks['no_shortcut_retry']=all(not any(is_chord(node) for node in ast.walk(loop)) for loop in loops)
    checks['required_native_lock_ui']=any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='recovery_control' and node.args and isinstance(node.args[0],ast.Constant) and node.args[0].value=='Мастер-пароль для разблокировки браузера' for node in ast.walk(lock_fn))
    checks['no_js_lock']=not any(isinstance(node,ast.Call) and ((isinstance(node.func,ast.Name) and node.func.id in ('invoke','lock_browser')) or (isinstance(node.func,ast.Attribute) and node.func.attr in ('evaluate','execute_script'))) for node in ast.walk(lock_fn))
    checks['original_error_propagates']=not any(isinstance(node,ast.ExceptHandler) for node in ast.walk(lock_fn))
    lock_block=ast.get_source_segment(SRC,lock_fn)
    checks['receipt_before_and_after']="'before':before" in lock_block and "'after':recovery_focus_receipt()" in lock_block
    checks['receipt_on_failure_path']=any(isinstance(node,ast.Try) and node.finalbody and "'chord_receipt':observed" in ''.join(ast.get_source_segment(SRC,part) for part in node.finalbody) for node in ast.walk(lock_fn))
    checks['one_physical_address_click']=sum(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name) and node.func.value.id=='gui' and node.func.attr=='click' for node in ast.walk(lock_fn))==1
    checks['scoped_l_observer']=any(isinstance(node,ast.With) and any(isinstance(item.context_expr,ast.Call) and isinstance(item.context_expr.func,ast.Name) and item.context_expr.func.id=='recovery_l_chord_receipt' for item in node.items) and any(is_chord(child) for child in ast.walk(node)) for node in ast.walk(lock_fn))
    ready_fn=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='recovery_shortcut_ready')
    namespace={};exec(compile(ast.Module(body=[ready_fn],type_ignores=[]),'<ready>','exec'),namespace)
    ready=namespace['recovery_shortcut_ready']
    prerequisites=('foreground_is_main','active_is_main','focus_root_is_main','focus_is_child_of_main','ctrl_released','shift_released','alt_released','win_released')
    good=dict.fromkeys(prerequisites,True)
    checks['readiness_all_prerequisites']=ready(good)
    checks['readiness_rejects_each_false_or_missing']=all(not ready({**good,key:False}) and not ready({k:v for k,v in good.items() if k!=key}) for key in prerequisites)
    checks['readiness_requires_bool']=not ready({**good,'foreground_is_main':1})
    hook_fn=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='recovery_l_chord_receipt')
    hook_source=ast.get_source_segment(SRC,hook_fn)
    checks['observer_only_records_l']="key.vkCode==0x4c or key.scanCode==0x26" in hook_source
    checks['observer_removed_in_finally']=any(isinstance(node,ast.Try) and node.finalbody and 'UnhookWindowsHookEx' in ''.join(ast.get_source_segment(SRC,part) for part in node.finalbody) for node in ast.walk(hook_fn))
    checks['observer_never_replaces_input']='CallNextHookEx' in hook_source and all(value not in hook_source for value in ('SendInput','keybd_event','PostMessageW','set_value'))

    # Санитизация квитанции: только фиксированные поля, без PID/заголовков/путей
    receipt_fn = SRC[SRC.index('def recovery_focus_receipt'):SRC.index('def recovery_lock')]
    checks['receipt_fields_fixed'] = all(key in receipt_fn for key in
        ("'owned_foreground'", "'focus_role'", "'ctrl_released'", "'shift_released'", "'uia_gate'"))
    checks['receipt_no_raw_values'] = "'title'" not in receipt_fn and 'window_text' not in receipt_fn \
        and "receipt['pid" not in receipt_fn and "receipt['hwnd" not in receipt_fn \
        and "receipt['title" not in receipt_fn and "receipt['path" not in receipt_fn
    checks['uia_gate_bool_states'] = "'present'" in receipt_fn and "'missing'" in receipt_fn

    failed = [name for name, ok in checks.items() if not ok]
    print(json.dumps({'recovery_focus_checks': 'PASS' if not failed else 'FAIL', 'failed': failed}))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
