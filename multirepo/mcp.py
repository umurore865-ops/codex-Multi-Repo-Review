"""Small stdio-only MCP adapter. No host internals or MCP UI claims.

Implements the documented newline JSON-RPC transport, lifecycle, ping and tools.
All actual Git work is delegated to the separately testable core module.
"""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys

from . import __version__
from .core import ReviewError, ScanPolicy, comparison, discover, file_diff, probe

ROOT = Path(__file__).resolve().parent.parent
TOOLS = [
    {'name': 'open_workspace', 'description': '启动本地主机上的多仓库只读浏览器面板。返回 URL 不代表界面已经显示；需打开并核对。',
     'inputSchema': {'type': 'object', 'properties': {'roots': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 32}}, 'required': ['roots'], 'additionalProperties': False},
     'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'openWorldHint': False}},
    {'name': 'discover_repositories', 'description': '有预算地发现指定工作区中的仓库和 worktree，并报告扫描覆盖情况。',
     'inputSchema': {'type': 'object', 'properties': {'roots': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1, 'maxItems': 32}, 'manual': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 64}, 'policy': {'type': 'object'}}, 'required': ['roots'], 'additionalProperties': False},
     'annotations': {'readOnlyHint': True, 'openWorldHint': False}},
    {'name': 'read_comparison', 'description': '在明确工作目录中验证引用并读取文件清单，可按仓库内文件路径读取 diff。四种模式：unstaged / staged / commit / base。',
     'inputSchema': {'type': 'object', 'properties': {'path': {'type': 'string'}, 'mode': {'enum': ['unstaged', 'staged', 'commit', 'base']}, 'reference': {'type': 'string'}, 'file': {'type': 'string', 'description': '清单中的仓库相对路径（不是文件 ID）'}}, 'required': ['path', 'mode'], 'additionalProperties': False},
     'annotations': {'readOnlyHint': True, 'openWorldHint': False}}
]


def launch(roots):
    args = [sys.executable, str(ROOT / 'review.py'), 'serve']
    for root in roots:
        args += ['--root', str(Path(root).expanduser().resolve())]
    # PLUGIN_DATA is host-provided when available; otherwise the CLI default applies.
    if os.environ.get('PLUGIN_DATA'):
        args += ['--state-dir', os.environ['PLUGIN_DATA']]
    child = subprocess.Popen(args, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, start_new_session=True)
    selector = selectors.DefaultSelector()
    selector.register(child.stdout, selectors.EVENT_READ)
    try:
        if not selector.select(timeout=15):
            child.terminate()
            raise ReviewError('startup_timeout', '面板启动超时，请检查本机端口权限。')
        line = child.stdout.readline(16384)
        if not line:
            reason = child.stderr.read(8192).decode('utf-8', 'replace')
            raise ReviewError('startup_failed', '面板未能启动。', reason=reason)
        return json.loads(line)
    finally:
        selector.close()
        child.stdout.close()
        child.stderr.close()


def call_tool(name, args):
    if not isinstance(args, dict):
        raise ReviewError('invalid_request', '工具参数必须为对象。')
    schema = next((t['inputSchema'] for t in TOOLS if t['name'] == name), None)
    if schema is None:
        raise ReviewError('unknown_tool', '工具不存在。')
    if set(args) - set(schema['properties']) or set(schema['required']) - set(args):
        raise ReviewError('invalid_request', '工具参数缺失或包含未知字段。')
    if name in ('open_workspace', 'discover_repositories'):
        roots = args['roots']
        if not isinstance(roots, list) or not 1 <= len(roots) <= 32 or any(not isinstance(p, str) or not Path(p).is_absolute() for p in roots):
            raise ReviewError('invalid_config', '请提供 1–32 个当前 Git 主机上的绝对扫描根路径。')
        if name == 'open_workspace':
            return launch(roots)
        manual = args.get('manual', [])
        if not isinstance(manual, list) or len(manual) > 64 or any(not isinstance(p, str) for p in manual):
            raise ReviewError('invalid_config', '手动路径配置无效。')
        return discover(roots, manual, ScanPolicy.parse(args.get('policy')))
    if not isinstance(args['path'], str) or not Path(args['path']).is_absolute():
        raise ReviewError('invalid_config', '请使用 Git 主机上的绝对工作目录路径。')
    repo = probe(args['path'])
    result = comparison(repo, 'mcp-explicit-path', args['mode'], args.get('reference', ''))
    if args.get('file') is not None:
        # A fresh explicit comparison is resolved in this same repo on every call.
        selected = next((f for f in result['files'] if f['path'] == args['file']), None)
        if selected is None:
            raise ReviewError('file_not_found', '文件不在此仓库本次比较清单中。')
        result['diff'] = file_diff(repo, result, selected['id'])
    return {key: value for key, value in result.items() if not key.startswith('_')}


def dispatch(request):
    method = request.get('method')
    if method == 'initialize':
        requested = request.get('params', {}).get('protocolVersion')
        version = requested if requested in ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25') else '2025-06-18'
        return {'protocolVersion': version, 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'multi-repo-review', 'version': __version__}}
    if method == 'ping':
        return {}
    if method == 'tools/list':
        return {'tools': TOOLS}
    if method == 'tools/call':
        try:
            params = request.get('params', {})
            result = call_tool(params.get('name'), params.get('arguments', {}))
            return {'content': [{'type': 'text', 'text': json.dumps(result, ensure_ascii=True)}],
                    'structuredContent': result, 'isError': False}
        except Exception as exc:
            error = exc if isinstance(exc, ReviewError) else ReviewError('tool_failed', '工具读取失败。', reason=str(exc))
            return {'content': [{'type': 'text', 'text': json.dumps(error.json(), ensure_ascii=True)}], 'isError': True}
    raise ReviewError('method_not_found', '不支持的 JSON-RPC 方法。')


def main():
    for line in sys.stdin.buffer:
        request = None
        try:
            if len(line) > 1_000_000:
                raise ValueError('请求超过预算')
            request = json.loads(line)
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                raise ValueError('需要 JSON-RPC 2.0 对象')
            if 'id' not in request:
                continue
            response = {'jsonrpc': '2.0', 'id': request['id'], 'result': dispatch(request)}
        except Exception as exc:
            code = -32601 if isinstance(exc, ReviewError) and exc.code == 'method_not_found' else -32600
            response = {'jsonrpc': '2.0', 'id': request.get('id') if isinstance(request, dict) else None,
                        'error': {'code': code, 'message': str(exc)}}
        print(json.dumps(response, ensure_ascii=True), flush=True)
