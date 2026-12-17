"""Print explicit registration for the bundled tool server. No config is changed."""
import argparse
import json
from pathlib import Path
import sys


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--project-root',required=True)
    p.add_argument('--format',choices=['json','codex'],default='json')
    args=p.parse_args()
    root=Path(args.project_root).resolve()
    if not root.is_dir():p.error('business root missing')
    server=Path(__file__).resolve().parents[1]/'core/mcp_server.py'
    argv=['-X','utf8',str(server),'--project-root',str(root)]
    if args.format=='codex':
        print('[mcp_servers.hpp]\ncommand = '+json.dumps(sys.executable)+'\nargs = '+json.dumps(argv))
    else:
        print(json.dumps({'mcpServers':{'hpp':{'command':sys.executable,'args':argv}}},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
