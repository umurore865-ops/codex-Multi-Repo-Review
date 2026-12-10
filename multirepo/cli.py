from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from .core import ReviewError, ScanPolicy, discover
from .server import ReviewHTTPServer


def main():
    parser = argparse.ArgumentParser(description='Multi Repo Review — 本地只读多仓库差异面板')
    sub = parser.add_subparsers(dest='command', required=True)
    serve = sub.add_parser('serve', help='启动仅监听 loopback 的只读面板')
    serve.add_argument('--root', action='append', required=True)
    serve.add_argument('--state-dir', default=os.environ.get('PLUGIN_DATA') or str(Path.home() / '.local/state/multi-repo-review'))
    serve.add_argument('--port', type=int, default=0)
    scan = sub.add_parser('scan', help='独立运行仓库发现，输出 JSON')
    scan.add_argument('--root', action='append', required=True)
    scan.add_argument('--policy', help='扫描策略 JSON 文件')
    scan.add_argument('--manual', action='append', default=[])
    sub.add_parser('mcp', help='运行 MCP stdio 适配器')
    args = parser.parse_args()
    try:
        if args.command == 'mcp':
            from .mcp import main as mcp_main
            return mcp_main()
        if args.command == 'scan':
            policy = ScanPolicy.parse(json.loads(Path(args.policy).read_text()) if args.policy else {})
            print(json.dumps(discover(args.root, args.manual, policy), ensure_ascii=True, indent=2))
            return
        server = ReviewHTTPServer(args.root, args.state_dir, args.port)
        print(json.dumps(server.descriptor()), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            for job in server.workspace.jobs.values():
                job['cancel'].set()
            server.server_close()
    except (ReviewError, OSError, ValueError) as exc:
        error = exc.json() if isinstance(exc, ReviewError) else {'code': 'startup_failed', 'message': str(exc)}
        print(json.dumps({'error': error}), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main() or 0)
