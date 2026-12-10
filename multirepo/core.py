"""Git is the diff engine. All subprocesses have explicit cwd and budgets."""
from __future__ import annotations

import fnmatch
from collections import deque
import hashlib
import os
from pathlib import Path
import socket
import stat
import subprocess
import threading
import time
from dataclasses import dataclass, field, asdict


class ReviewError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    def json(self):
        return {'code': self.code, 'message': self.message, 'details': self.details}


def digest(*values):
    return hashlib.sha256('\0'.join(map(str, values)).encode('utf-8', 'surrogateescape')).hexdigest()[:32]


def host_identity():
    # Never expose machine-id; a deployment can supply its own stable host ID.
    configured = os.environ.get('MULTIREPO_HOST_ID')
    if configured:
        return digest('configured-host', configured)
    for path in ('/etc/machine-id', '/var/lib/dbus/machine-id'):
        try:
            return digest(socket.gethostname(), Path(path).read_text().strip())
        except OSError:
            pass
    return digest(socket.gethostname(), str(Path.home()))


def location_identity(path):
    s = os.stat(path)
    # Stable through moves on filesystems with stable inodes. Copy/reclone is new.
    return f'{s.st_dev}:{s.st_ino}' if s.st_ino else str(Path(path).resolve())


HOST_ID = host_identity()


def git(path, *args, limit=8_000_000, timeout=15, truncate=False, allowed=(0,)):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_PAGER='cat', LC_ALL='C.UTF-8')
    cmd = ['git', '--no-optional-locks', '--literal-pathspecs', '-c', 'core.fsmonitor=false',
           '-c', 'core.quotePath=false', '-c', 'color.ui=false', '-C', str(path), *args]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env)
    except (OSError, ValueError) as exc:
        raise ReviewError('git_unavailable', '无法启动 Git；请检查 Git 安装及仓库路径。', reason=str(exc))
    chunks, errors, overflow = [], [], threading.Event()

    def read(stream, output, budget):
        count = 0
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            output.append(chunk[:max(0, budget - count)])
            count += len(chunk)
            if count > budget:
                overflow.set()
                proc.kill()
                break
        stream.close()

    threads = [threading.Thread(target=read, args=(proc.stdout, chunks, limit), daemon=True),
               threading.Thread(target=read, args=(proc.stderr, errors, 32768), daemon=True)]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc.wait()
    for thread in threads:
        thread.join()
    if timed_out:
        raise ReviewError('git_timeout', 'Git 读取超时；请缩小范围后重试。', seconds=timeout)
    data = b''.join(chunks)
    if overflow.is_set():
        if truncate:
            return data, True
        raise ReviewError('result_too_large', '文件清单超过读取预算；未将其视为无差异。', limit=limit)
    if proc.returncode not in allowed:
        raise ReviewError('git_failed', 'Git 执行失败。', exitCode=proc.returncode,
                          reason=b''.join(errors).decode('utf-8', 'replace')[:4000])
    return data, False


def gtext(path, *args):
    return git(path, *args, limit=65536)[0].decode('utf-8', 'surrogateescape').removesuffix('\n')


@dataclass
class Repository:
    id: str
    repositoryId: str
    hostId: str
    path: str
    commonDir: str
    gitDir: str
    branch: str
    head: str | None
    state: str = 'available'

    def json(self):
        return asdict(self)


def probe(path, exact=False):
    try:
        real = Path(path).expanduser().resolve(strict=True)
        if not real.is_dir():
            raise OSError('路径不是目录')
        if not os.access(real, os.R_OK | os.X_OK):
            raise OSError('目录无读取或搜索权限')
        marker = real / '.git'
        if marker.exists() and not os.access(marker, os.R_OK | (os.X_OK if marker.is_dir() else 0)):
            raise OSError('Git 元数据无读取权限')
    except (OSError, RuntimeError) as exc:
        raise ReviewError('repository_unavailable', '仓库路径不可访问；请刷新或补充移动后的路径。', path=str(path), reason=str(exc))
    try:
        top = Path(gtext(real, 'rev-parse', '--show-toplevel')).resolve(strict=True)
        if exact and top != real:
            raise ReviewError('not_repository_boundary', '此目录不是独立仓库边界。', path=str(real))
        common = Path(gtext(top, 'rev-parse', '--path-format=absolute', '--git-common-dir')).resolve(strict=True)
        gitdir = Path(gtext(top, 'rev-parse', '--absolute-git-dir')).resolve(strict=True)
        repo_id = digest(HOST_ID, location_identity(common))
        work_id = digest(repo_id, location_identity(gitdir), location_identity(top))
        # A detached HEAD is different from an unreadable or corrupt HEAD.
        ref = git(top, 'symbolic-ref', '--quiet', 'HEAD', limit=65536, allowed=(0, 1))[0].decode('utf-8', 'surrogateescape').strip()
        branch = ref.removeprefix('refs/heads/') if ref else '(detached)'
        try:
            head = gtext(top, 'rev-parse', '--verify', 'HEAD^{commit}')
        except ReviewError as exc:
            if exc.code != 'git_failed':
                raise
            existing = gtext(top, 'for-each-ref', '--format=%(refname)', '--', ref) if ref else '(detached)'
            if existing:
                raise ReviewError('invalid_head', '仓库 HEAD 无法解析，不能将其视为尚无提交。', path=str(top))
            head = None  # A symbolic branch with no ref is genuinely unborn.
        return Repository(work_id, repo_id, HOST_ID, str(top), str(common), str(gitdir), branch, head)
    except OSError as exc:
        raise ReviewError('repository_unavailable', 'Git 元数据不可访问。', path=str(real), reason=str(exc))


@dataclass
class ScanPolicy:
    maxDepth: int = 12
    maxDirectories: int = 30000
    maxEntries: int = 200000
    maxSeconds: float = 30
    excludes: list[str] = field(default_factory=list)
    followSymlinks: bool = False

    @classmethod
    def parse(cls, raw=None):
        raw = raw or {}
        if set(raw) - set(cls.__dataclass_fields__):
            raise ReviewError('invalid_config', '扫描配置包含未知字段。')
        p = cls(**raw)
        for name, lower, upper in [('maxDepth', 0, 100), ('maxDirectories', 1, 200000),
                                   ('maxEntries', 1, 2000000), ('maxSeconds', .01, 300)]:
            value = getattr(p, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not lower <= value <= upper:
                raise ReviewError('invalid_config', '扫描预算不在允许范围内。', field=name)
        if any(not isinstance(getattr(p, n), int) for n in ('maxDepth', 'maxDirectories', 'maxEntries')):
            raise ReviewError('invalid_config', '目录、条目与深度预算必须为整数。')
        if not isinstance(p.followSymlinks, bool) or not isinstance(p.excludes, list) or any(not isinstance(x, str) for x in p.excludes):
            raise ReviewError('invalid_config', '排除目录必须为字符串数组，跟随链接必须为布尔值。')
        return p


def discover(roots, manual=(), policy=None, cancel=None, progress=None):
    p = policy or ScanPolicy()
    start = time.monotonic()
    found, seen, issues = {}, set(), []
    counts = {'directories': 0, 'entries': 0, 'excluded': 0, 'symlinks': 0, 'metadata': 0, 'issueCount': 0}
    stop_reason = None

    def issue(kind, path, reason=''):
        counts['issueCount'] += 1
        if len(issues) < 200:
            issues.append({'kind': kind, 'path': str(path), 'reason': reason})

    def emit():
        if progress:
            progress({'counts': dict(counts), 'repositories': [r.json() for r in found.values()],
                      'elapsed': round(time.monotonic() - start, 2)})

    def budget():
        nonlocal stop_reason
        if cancel and cancel.is_set():
            stop_reason = 'cancelled'
        elif time.monotonic() - start >= p.maxSeconds:
            stop_reason = 'time_budget'
        elif counts['directories'] >= p.maxDirectories:
            stop_reason = 'directory_budget'
        elif counts['entries'] >= p.maxEntries:
            stop_reason = 'entry_budget'
        return stop_reason is not None

    stack = deque()
    for raw in roots:
        if budget():
            break
        root = Path(raw).expanduser().absolute()
        try:
            if gtext(root, 'rev-parse', '--is-inside-git-dir') == 'true':
                counts['metadata'] += 1
                issue('git_metadata_root', root, '指定根路径位于 Git 元数据中，未进入扫描。')
                continue
        except ReviewError:
            pass
        try:
            repo = probe(root)
            found[repo.id] = repo
        except ReviewError:
            pass  # A workspace need not be a repository.
        stack.append((root, root, 0))
    for raw in manual:
        if budget():
            break
        try:
            repo = probe(raw)
            found[repo.id] = repo
        except ReviewError as exc:
            issue('manual_invalid', raw, exc.message)
    while stack:
        if budget():
            break
        directory, root, depth = stack.popleft()  # Breadth first: several roots share the budget fairly.
        try:
            real = directory.resolve(strict=True)
            inode = location_identity(real)
            if inode in seen:
                issue('duplicate_or_cycle', directory)
                continue
            seen.add(inode)
            counts['directories'] += 1
            if real.name == '.git' or ((real / 'HEAD').is_file() and
                    ((real / 'objects').is_dir() or (real / 'commondir').is_file())):
                counts['metadata'] += 1
                continue  # Never recurse into object stores, including bare Git dirs.
            if (real / '.git').exists():
                try:
                    repo = probe(real, exact=True)
                    found[repo.id] = repo
                except ReviewError as exc:
                    issue('invalid_repository', real, exc.message)
            with os.scandir(real) as entries:
                for entry in entries:
                    if budget():
                        break
                    counts['entries'] += 1
                    if entry.name == '.git':
                        counts['metadata'] += 1
                        continue
                    child = directory / entry.name  # Preserve lexical path under a followed root/link.
                    relative = str(directory.relative_to(root) / entry.name)
                    if any(fnmatch.fnmatch(relative, pattern) or fnmatch.fnmatch(entry.name, pattern) for pattern in p.excludes):
                        counts['excluded'] += 1
                        continue
                    try:
                        if entry.is_symlink():
                            counts['symlinks'] += 1
                            if not p.followSymlinks:
                                if entry.is_dir():
                                    issue('symlink_skipped', child)
                                continue
                        if entry.is_dir(follow_symlinks=p.followSymlinks):
                            if depth >= p.maxDepth:
                                issue('depth_limit', child)
                            else:
                                stack.append((child, root, depth + 1))
                    except OSError as exc:
                        issue('unreadable', child, str(exc))
        except (OSError, RuntimeError) as exc:
            issue('unreadable', directory, str(exc))
        emit()
    emit()
    return {'repositories': [r.json() for r in found.values()], 'counts': counts, 'issues': issues,
            'issuesTruncated': counts['issueCount'] > len(issues), 'stopReason': stop_reason,
            'coverage': 'partial' if stop_reason or counts['issueCount'] else 'within_policy',
            'policy': asdict(p), 'roots': list(roots), 'manual': list(manual),
            'elapsed': round(time.monotonic() - start, 2)}


def resolve(repo, ref):
    if not isinstance(ref, str) or not ref or len(ref) > 512 or ref.startswith('-') or '\0' in ref:
        raise ReviewError('invalid_reference', '请输入此仓库中的提交号或引用。', reference=ref)
    try:
        return gtext(repo.path, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}')
    except ReviewError as exc:
        if exc.code in ('git_timeout', 'git_unavailable', 'result_too_large'):
            raise
        raise ReviewError('invalid_reference', '该提交或引用在当前仓库中不存在。', reference=ref, repositoryId=repo.id)


def validate_repo(repo):
    current = probe(repo.path, exact=True)
    if current.id != repo.id:
        raise ReviewError('repository_replaced', '此路径已属于另一个仓库或工作目录；请重新扫描。')
    return current


def overview(repo):
    validate_repo(repo)
    data = git(repo.path, 'status', '--porcelain=v1', '-z', '--untracked-files=normal', '--ignore-submodules=none')[0]
    staged = unstaged = untracked = conflicts = 0
    records = iter(data.split(b'\0'))
    for record in records:
        if not record:
            continue
        x, y = record[:1], record[1:2]
        if x == b'?':
            untracked += 1
            continue
        staged += x not in (b' ', b'?')
        unstaged += y not in (b' ', b'?')
        conflicts += b'U' in (x, y) or record[:2] in (b'AA', b'DD')
        if b'R' in (x, y) or b'C' in (x, y):
            next(records, None)
    return {'staged': staged, 'unstaged': unstaged, 'untracked': untracked, 'conflicts': conflicts,
            'untrackedUnit': 'Git normal 模式；目录可能合并计数'}


def comparison(repo, workspace_id, mode='unstaged', reference=''):
    current = validate_repo(repo)
    root_commit = False
    if mode == 'unstaged':
        args, base, target = ['diff'], 'INDEX（实时）', 'WORKTREE（实时，含未跟踪）'
    elif mode == 'staged':
        args = ['diff', '--cached'] + ([current.head] if current.head else [])
        base, target = current.head or 'EMPTY（未出生分支）', 'INDEX（实时）'
    elif mode == 'commit':
        sha = resolve(current, reference)
        headers = git(repo.path, 'cat-file', 'commit', sha, limit=65536, truncate=True)[0].split(b'\n\n', 1)[0]
        parents = [line[7:].decode('ascii') for line in headers.splitlines() if line.startswith(b'parent ')]
        if parents:
            try:
                resolve(current, parents[0])
            except ReviewError as exc:
                if exc.code != 'invalid_reference':
                    raise
                raise ReviewError('missing_parent', '第一父提交在本地不可用（可能是浅克隆）；请补齐历史后重试。', parent=parents[0])
            base, target, args = parents[0], sha, ['diff', parents[0], sha]
        else:
            base, target, args, root_commit = 'EMPTY', sha, ['diff-tree', '--root', '--no-commit-id', '-r', sha], True
    elif mode == 'base':
        base, target = resolve(current, reference), resolve(current, 'HEAD')
        args = ['diff', base, target]
    else:
        raise ReviewError('invalid_mode', '未知比较模式。')
    data = git(repo.path, *args, '--no-ext-diff', '--no-textconv', '--ignore-submodules=none', '-M', '--name-status', '-z', '--')[0]
    parts = iter(data.split(b'\0'))
    files = []
    for status_bytes in parts:
        if not status_bytes:
            continue
        status_text = status_bytes.decode('ascii')
        first = next(parts).decode('utf-8', 'surrogateescape')
        old = first if status_text[:1] in ('R', 'C') else None
        path = next(parts).decode('utf-8', 'surrogateescape') if old is not None else first
        files.append({'status': status_text, 'path': path, 'oldPath': old, 'untracked': False})
    if mode == 'unstaged':
        untracked = git(repo.path, 'ls-files', '--others', '--exclude-standard', '-z')[0]
        files.extend({'status': '?', 'path': p.decode('utf-8', 'surrogateescape'), 'oldPath': None, 'untracked': True}
                     for p in untracked.split(b'\0') if p)
    if len(files) > 20000:
        raise ReviewError('result_too_large', '文件数量超过 20000 项，请缩小工作区或使用指定提交比较。')
    for index, f in enumerate(files):
        f['id'] = str(index)
    return {'workspaceId': workspace_id, 'hostId': HOST_ID, 'repositoryId': repo.repositoryId,
            'worktreeId': repo.id, 'mode': mode, 'reference': reference, 'base': base, 'target': target,
            'mergePolicy': 'first-parent' if mode == 'commit' else None,
            'files': files, 'state': 'changes' if files else 'empty', 'readAt': time.time(),
            '_args': args, '_rootCommit': root_commit}


def file_diff(repo, comparison_data, file_id, limit=200000):
    validate_repo(repo)
    if comparison_data['worktreeId'] != repo.id:
        raise ReviewError('comparison_mismatch', '比较结果不属于当前仓库，请重新载入。')
    file = next((f for f in comparison_data['files'] if f['id'] == file_id), None)
    if file is None:
        raise ReviewError('file_not_found', '文件不在本次比较清单中，请刷新。')
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1024 <= limit <= 2_000_000:
        raise ReviewError('invalid_config', '单文件 diff 预算须在 1024–2000000 字节之间。')
    if file['untracked']:
        path = Path(repo.path) / file['path']
        if not path.parent.resolve().is_relative_to(Path(repo.path)):
            raise ReviewError('path_outside_worktree', '文件父目录已指向工作目录外；请刷新。')
        try:
            info = path.lstat()
        except OSError:
            raise ReviewError('file_unavailable', '文件已移动或删除，请刷新。')
        if stat.S_ISDIR(info.st_mode):
            return {'patch': '独立仓库目录；请通过仓库扫描查看其内容。', 'binary': False, 'truncated': False}
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            raise ReviewError('unsupported_file', '无法读取此特殊文件。')
        data, truncated = git(repo.path, 'diff', '--no-index', '--no-ext-diff', '--no-textconv',
                              '--', os.devnull, str(path), limit=limit, truncate=True, allowed=(0, 1))
    else:
        paths = ([file['oldPath']] if file['oldPath'] else []) + [file['path']]
        data, truncated = git(repo.path, *comparison_data['_args'], '--no-ext-diff', '--no-textconv',
                              '--ignore-submodules=none', '--submodule=short', '-M', '--patch', '--', *paths, limit=limit, truncate=True)
    return {'patch': data.decode('utf-8', 'replace'), 'binary': b'Binary files ' in data or b'GIT binary patch' in data,
            'combined': b'\n@@@ ' in data,
            'truncated': truncated, 'limit': limit, 'readAt': time.time(),
            'encoding': 'UTF-8；不可解码字节显示为替换字符，未改写原文件'}
