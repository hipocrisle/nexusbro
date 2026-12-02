"""Synthetic plaintext-only checks. Native imports occur only inside the entrypoint."""
import io
import json
import os
import re
import secrets
import stat
import time

FILE_LIMIT = 32 * 1024 * 1024
TOTAL_LIMIT = 128 * 1024 * 1024


def scan_stream(stream, markers, limit, chunk=65536, deadline=None):
    """Return (complete, hit, byte_count); retain overlap across chunk boundaries."""
    if not markers or any(not m for m in markers) or chunk < 1:
        return False, False, 0
    overlap = max(map(len, markers)) - 1
    tail, count, hit = b'', 0, False
    while True:
        if deadline is not None and time.monotonic() > deadline:
            return False, hit, count
        data = stream.read(min(chunk, max(1, limit - count + 1)))
        if not data:
            return True, hit, count
        count += len(data)
        if count > limit:
            return False, hit, count
        joined = tail + data
        hit |= any(marker in joined for marker in markers)
        tail = joined[-overlap:] if overlap else b''


def scan_files(root, markers, *, file_limit=FILE_LIMIT, total_limit=TOTAL_LIMIT,
               count_limit=10000, seconds=15):
    """Walk only owned regular files using no-follow directory-relative opens.

    Unknown symlinks, hardlinks, special files, mutation and limits fail closed.
    Chromium singleton IPC symlinks are scanned as metadata, never traversed.
    Vault files are scanned with the same scanner as every other file.
    """
    result = dict(files_complete=False, files_no_hits=True, vault_file_scanned=False, chromium_ipc_links_observed=False)
    total = count = entries = 0
    deadline = time.monotonic() + seconds
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

    def walk(fd):
        nonlocal total, count, entries
        before_names = set(os.listdir(fd))
        for name in before_names:
            entries += 1
            if entries > count_limit or time.monotonic() > deadline:
                raise ValueError('count_or_deadline')
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if before.st_uid != os.getuid():
                raise ValueError('uid_mismatch')
            if stat.S_ISDIR(before.st_mode):
                child = os.open(name, flags | os.O_DIRECTORY, dir_fd=fd)
                try:
                    opened = os.fstat(child)
                    if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                        raise ValueError('directory_identity')
                    walk(child)
                finally:
                    os.close(child)
            elif stat.S_ISREG(before.st_mode) and before.st_nlink == 1:
                count += 1
                if before.st_size > file_limit or total + before.st_size > total_limit:
                    raise ValueError('size_limit')
                child = os.open(name, flags, dir_fd=fd)
                with os.fdopen(child, 'rb') as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                        raise ValueError('file_identity')
                    complete, hit, size = scan_stream(stream, markers,
                        min(file_limit, total_limit - total), deadline=deadline)
                    after = os.fstat(stream.fileno())
                total += size
                result['files_no_hits'] &= not hit
                if not complete or (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                    raise ValueError('file_mutated')
                if name == 'browser-vault.v1':
                    result['vault_file_scanned'] = True
            elif stat.S_ISLNK(before.st_mode):
                target = os.readlink(name, dir_fd=fd)
                known = (
                    name == 'RunningChromeVersion' and re.fullmatch(r'156\.0\.8078\.88', target)
                    or name == 'SingletonCookie' and re.fullmatch(r'[0-9]{1,30}', target)
                    or name == 'SingletonLock' and re.fullmatch(r'[A-Za-z0-9._-]{1,253}-[0-9]{1,12}', target)
                    or name == 'SingletonSocket' and re.fullmatch(r'/tmp/\.org\.chromium\.Chromium\.[A-Za-z0-9_-]{1,64}/SingletonSocket', target)
                )
                if not known:
                    family = {'RunningChromeVersion':'version','Last Browser':'browser','SingletonSocket':'socket','SingletonCookie':'cookie','SingletonLock':'lock'}.get(name,'other')
                    result['scan_unknown_link_' + family] = True
                    raise ValueError('unknown_link')
                # A known metadata link must not conceal a regular target file.
                try:
                    linked = os.stat(name, dir_fd=fd)
                except FileNotFoundError:
                    linked = None
                if linked is not None and not (name == 'SingletonSocket' and stat.S_ISSOCK(linked.st_mode) and linked.st_uid == os.getuid()):
                    raise ValueError('link_target_not_ipc')
                result['files_no_hits'] &= not any(marker in os.fsencode(target) for marker in markers)
                result['chromium_ipc_links_observed'] = True
            else:
                raise ValueError('unsupported_file_type')
        if set(os.listdir(fd)) != before_names:
            raise ValueError('directory_mutated')

    try:
        requested = os.fsdecode(os.fspath(root))
        if '..' in requested.split(os.sep):
            raise ValueError('parent_path')
        absolute = os.path.abspath(requested)
        fd = os.open(os.sep, flags | os.O_DIRECTORY)
        try:
            for component in absolute.split(os.sep):
                if not component:
                    continue
                child = os.open(component, flags | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
        except Exception:
            os.close(fd)
            raise
        try:
            if os.fstat(fd).st_uid != os.getuid():
                raise ValueError('root_uid')
            walk(fd)
        finally:
            os.close(fd)
        result['files_complete'] = count > 0
    except ValueError as error:
        reason = error.args[0] if error.args else ''
        if reason in ('count_or_deadline', 'uid_mismatch', 'directory_identity', 'size_limit', 'file_identity', 'file_mutated', 'unknown_link', 'link_target_not_ipc', 'unsupported_file_type', 'directory_mutated', 'parent_path', 'root_uid'):
            result['scan_failure_' + reason] = True
    except OSError:
        result['scan_failure_io'] = True
    except Exception:
        result['scan_failure_other'] = True
    return result


def stop_for_scan(device):
    process = device.app
    device.stop_app()
    return process is not None and device.app is None and process.poll() is not None


def verify_secret_canaries(device, client, owner, origin):
    """Main calls after website canaries, before Device.close/root cleanup.

    Return only booleans. Caller must additionally require successful cleanup.
    A failure is partial evidence, never a native PASS. No secret exception text.
    """
    checks = {key: False for key in ('fresh_vault', 'created', 'saved', 'reveal_exact',
        'diagnostic_complete', 'diagnostic_no_hits', 'files_complete',
        'files_no_hits', 'vault_file_scanned', 'reveal_result_cleared', 'app_stopped_before_scan', 'passed')}
    required = tuple(key for key in checks if key != 'passed')
    master = secrets.token_urlsafe(32)
    password = secrets.token_urlsafe(32)
    markers = tuple(value.encode('utf-8') for value in (master, password))
    try:
        from security_native import call
        checks['fresh_vault'] = call(client, 'security_vault', action='status', timeout=15) == {'exists': False, 'unlocked': False}
        if not checks['fresh_vault']:
            return checks
        created = call(client, 'security_vault', action='create', password=master, timeout=30)
        checks['created'] = isinstance(created, dict) and created.get('exists') is True and created.get('unlocked') is True
        if checks['created']:
            saved = call(client, 'security_passwords', action='save', timeout=15, data={
                'super_id': owner, 'origin': origin, 'username': 'synthetic-canary',
                'title': 'Synthetic canary', 'password': password})
            checks['saved'] = isinstance(saved, dict) and isinstance(saved.get('id'), str) and bool(saved['id'])
            if checks['saved']:
                checks['reveal_exact'] = call(client, 'security_passwords', action='reveal',
                    data={'id': saved['id']}, timeout=15) == password
        diagnostic = call(client, 'diagnostika', timeout=15)
        if isinstance(diagnostic, (str, dict, list)) and diagnostic:
            raw = (diagnostic if isinstance(diagnostic, str) else json.dumps(diagnostic, ensure_ascii=False)).encode('utf-8')
            complete, hit, _ = scan_stream(io.BytesIO(raw), markers, FILE_LIMIT)
            checks['diagnostic_complete'] = complete
            checks['diagnostic_no_hits'] = not hit
        client.js('window.__securityNativeResult=null;true')
        checks['reveal_result_cleared'] = True
        checks['app_stopped_before_scan'] = stop_for_scan(device)
        checks.update(scan_files(device.root, markers))
        checks['passed'] = all(checks[key] for key in required)
    except Exception:
        # Never stringify native exceptions: they may contain submitted secrets.
        pass
    finally:
        # Remove the helper's JS result (reveal plaintext) without serializing it.
        try:
            if not checks['reveal_result_cleared']:
                client.js('window.__securityNativeResult=null;true')
        except Exception:
            checks['passed'] = False
    return checks
