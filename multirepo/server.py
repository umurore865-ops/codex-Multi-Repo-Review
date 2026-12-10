"""Loopback-only UI adapter; the Git layer has no HTTP dependency."""
from __future__ import annotations

from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import threading
import time
from urllib.parse import urlsplit

from .core import (HOST_ID, Repository, ReviewError, ScanPolicy, comparison, digest,
                   discover, file_diff, overview, probe)

UI_ROOT = Path(__file__).resolve().parent.parent / 'ui'


class Workspace:
    def __init__(self, roots, state_dir):
        if not roots or len(roots) > 32:
            raise ReviewError('invalid_config', '请提供 1–32 个扫描根路径。')
        self.roots = [str(Path(p).expanduser().resolve()) for p in roots]
        self.id = digest(HOST_ID, *sorted(set(self.roots)))
        self.repos = {}
        self.comparisons = OrderedDict()
        self.jobs = OrderedDict()
        self.lock = threading.RLock()
        self.state_file = Path(state_dir) / 'preferences.json'
        try:
            self.preferences = json.loads(self.state_file.read_text())
            if not isinstance(self.preferences, dict):
                self.preferences = {}
        except (OSError, ValueError):
            self.preferences = {}

    def prefkey(self, repo_id):
        return self.id + ':' + repo_id

    def preferences_for(self, repo_id):
        return self.preferences.get(self.prefkey(repo_id), {'mode': 'unstaged', 'reference': ''})

    def save_preference(self, repo_id, mode, reference):
        with self.lock:
            self.preferences[self.prefkey(repo_id)] = {'mode': mode, 'reference': reference}
            self.persist()

    def persist(self):
        with self.lock:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix('.tmp')
            tmp.write_text(json.dumps(self.preferences, ensure_ascii=True), encoding='utf-8')
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
            tmp.replace(self.state_file)

    def get_repo(self, repo_id):
        with self.lock:
            repo = self.repos.get(repo_id)
        if not repo:
            raise ReviewError('unknown_repository', '仓库尚未登记；请先扫描或手动补充路径。')
        return repo

    def start_scan(self, raw_policy=None, manual=()):
        policy = ScanPolicy.parse(raw_policy)
        if not isinstance(manual, list) or len(manual) > 64 or any(not isinstance(p, str) for p in manual):
            raise ReviewError('invalid_config', '手动补充路径必须为数组，最多 64 项。')
        with self.lock:
            if any(j['state'] == 'running' for j in self.jobs.values()):
                raise ReviewError('scan_running', '扫描正在进行；请等待或取消后重试。')
            self.preferences['scan:' + self.id] = {'manual': manual, 'policy': raw_policy or {}}
            self.persist()
            job_id = secrets.token_hex(12)
            job = {'id': job_id, 'state': 'running', 'cancel': threading.Event(), 'progress': {}, 'result': None}
            self.jobs[job_id] = job
            while len(self.jobs) > 8:
                self.jobs.popitem(last=False)

        def update(data):
            with self.lock:
                job['progress'] = data

        def run():
            try:
                result = discover(self.roots, manual, policy, job['cancel'], update)
                with self.lock:
                    discovered = {r['id']: Repository(**r) for r in result['repositories']}
                    # Preserve absent entries so truncated scans never masquerade as removal.
                    for key, previous in self.repos.items():
                        if key not in discovered:
                            previous.state = 'not_seen'
                            discovered[key] = previous
                    self.repos = discovered
                    result['repositories'] = [r.json() for r in discovered.values()]
                    job['result'], job['state'] = result, 'done'
            except Exception as exc:
                with self.lock:
                    error = exc if isinstance(exc, ReviewError) else ReviewError('scan_failed', '扫描失败，请检查路径和权限。', reason=str(exc))
                    job['error'], job['state'] = error.json(), 'failed'

        threading.Thread(target=run, daemon=True).start()
        return {'jobId': job_id}

    def call(self, operation, data):
        if operation == 'info':
            with self.lock:
                return {'workspaceId': self.id, 'hostId': HOST_ID, 'hostName': socket.gethostname(),
                        'roots': self.roots, 'repositories': [r.json() for r in self.repos.values()],
                        'preferences': {key: self.preferences_for(key) for key in self.repos},
                        'scanSettings': self.preferences.get('scan:' + self.id)}
        if operation == 'configure':
            roots = data.get('roots')
            if not isinstance(roots, list) or not 1 <= len(roots) <= 32 or any(not isinstance(p, str) or not Path(p).is_absolute() for p in roots):
                raise ReviewError('invalid_config', '请提供 1–32 个 Git 主机上的绝对扫描根路径。')
            with self.lock:
                if any(j['state'] == 'running' for j in self.jobs.values()):
                    raise ReviewError('scan_running', '请先等待扫描结束或取消扫描。')
                self.roots = [str(Path(p).expanduser().resolve()) for p in roots]
                self.id = digest(HOST_ID, *sorted(set(self.roots)))
                self.repos.clear()
                self.comparisons.clear()
            return self.call('info', {})
        if operation == 'scan':
            return self.start_scan(data.get('policy'), data.get('manual', []))
        if operation in ('scan-status', 'cancel'):
            with self.lock:
                job = self.jobs.get(data.get('jobId'))
                if not job:
                    raise ReviewError('unknown_scan', '扫描记录已过期，请重新扫描。')
                if operation == 'cancel':
                    job['cancel'].set()
                return {k: v for k, v in job.items() if k != 'cancel'}
        repo = self.get_repo(data.get('repository'))
        if operation == 'overview':
            return overview(repo)
        if operation == 'compare':
            mode, ref = data.get('mode', 'unstaged'), data.get('reference', '')
            # Store invalid refs too, scoped to this worktree, so switching never borrows another ref.
            if mode not in ('unstaged', 'staged', 'commit', 'base') or not isinstance(ref, str) or len(ref) > 512:
                raise ReviewError('invalid_config', '比较配置无效。')
            self.save_preference(repo.id, mode, ref)
            result = comparison(repo, self.id, mode, ref)
            result['id'] = secrets.token_hex(16)
            with self.lock:
                self.comparisons[result['id']] = result
                while len(self.comparisons) > 128:
                    self.comparisons.popitem(last=False)
            return {k: v for k, v in result.items() if not k.startswith('_')}
        if operation == 'diff':
            with self.lock:
                result = self.comparisons.get(data.get('comparison'))
            if not result:
                raise ReviewError('comparison_expired', '比较清单已过期，请重新载入文件列表。')
            return file_diff(repo, result, data.get('file'), data.get('limit', 200000))
        raise ReviewError('unknown_operation', '不支持此操作。')


class ReviewHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, roots, state_dir, port=0, token=None):
        self.workspace = Workspace(roots, state_dir)
        self.token = token or secrets.token_urlsafe(32)
        self.busy = threading.BoundedSemaphore(8)
        super().__init__(('127.0.0.1', port), Handler)
        self.origin = f'http://127.0.0.1:{self.server_port}'

    def descriptor(self):
        return {'url': self.origin + '/#' + self.token, 'pid': os.getpid(),
                'workspaceId': self.workspace.id, 'hostId': HOST_ID,
                'hostName': socket.gethostname(), 'roots': self.workspace.roots,
                'transport': 'loopback-browser', 'nativeChangesProvider': False}


class Handler(BaseHTTPRequestHandler):
    server: ReviewHTTPServer

    def log_message(self, *args):
        pass  # Never log URL tokens or repository paths.

    def response(self, status, data, content_type='application/json; charset=utf-8'):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def valid_host(self):
        return self.headers.get('Host') == f'127.0.0.1:{self.server.server_port}'

    def do_GET(self):
        if not self.valid_host():
            return self.response(403, {'error': {'code': 'wrong_host', 'message': '请使用启动时的本地地址。'}})
        files = {'/': ('index.html', 'text/html; charset=utf-8'),
                 '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                 '/diff.mjs': ('diff.mjs', 'text/javascript; charset=utf-8'),
                 '/style.css': ('style.css', 'text/css; charset=utf-8')}
        item = files.get(urlsplit(self.path).path)
        if not item:
            return self.response(404, {'error': {'code': 'not_found', 'message': '页面不存在。'}})
        self.response(200, (UI_ROOT / item[0]).read_bytes(), item[1])

    def do_POST(self):
        if not self.valid_host() or self.headers.get('Origin', self.server.origin) != self.server.origin:
            return self.response(403, {'error': {'code': 'wrong_origin', 'message': '请从本地查看器访问。'}})
        if not secrets.compare_digest(self.headers.get('X-Workspace-Token', ''), self.server.token):
            return self.response(401, {'error': {'code': 'unauthorized', 'message': '会话已失效，请使用启动时的完整链接重新打开。'}})
        if not self.server.busy.acquire(blocking=False):
            return self.response(429, {'error': {'code': 'busy', 'message': '读取任务较多，请稍后刷新。'}})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 65536 or 'application/json' not in self.headers.get('Content-Type', ''):
                raise ReviewError('invalid_request', '请求格式无效。')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ReviewError('invalid_request', '请求必须为对象。')
            operation = urlsplit(self.path).path.removeprefix('/api/')
            if operation == 'stop':
                self.response(200, {'stopped': True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            result = self.server.workspace.call(operation, data)
            self.response(200, result)
        except ReviewError as exc:
            self.response(400, {'error': exc.json()})
        except (ValueError, TypeError, KeyError) as exc:
            self.response(400, {'error': {'code': 'invalid_request', 'message': '请求格式无效。', 'details': {'reason': str(exc)}}})
        except Exception as exc:
            self.response(500, {'error': {'code': 'load_failed', 'message': '读取失败，请刷新后重试。', 'details': {'reason': str(exc)}}})
        finally:
            self.server.busy.release()
