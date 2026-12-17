"""Bundled MCP stdio transport. Five tools, one host-pinned project, no network service."""
import argparse
import json
from pathlib import Path
import sys

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    __package__='core'
sys.dont_write_bytecode=True

from . import tool_api
from .common import Reject,canonical


def serve(root,stream,output):
    initialized=False
    ready=False
    def send(value):
        output.write(canonical(value)+'\n')
        output.flush()
    for raw in stream:
        request=None
        try:
            request=json.loads(raw)
            if not isinstance(request,dict) or request.get('jsonrpc')!='2.0' or not isinstance(request.get('method'),str):
                send(dict(jsonrpc='2.0',id=request.get('id') if isinstance(request,dict) else None,error=dict(code=-32600,message='Invalid Request')))
                continue
            method=request['method']
            params=request.get('params',{})
            if not isinstance(params,dict):
                if 'id' in request:
                    send(dict(jsonrpc='2.0',id=request['id'],error=dict(code=-32602,message='params must be an object')))
                continue
            if method=='notifications/initialized':
                ready=initialized
                continue
            if 'id' not in request:continue
            if method=='initialize':
                initialized=True
                result=dict(protocolVersion='2025-06-18',capabilities={'tools':{'listChanged':False}},
                            serverInfo=dict(name='harness-project-plan',version='2.1.0'),
                            instructions='Use hpp_start first. Tools enforce project gates. User inputs still require capture or an enabled host hook.')
            elif method=='ping':result={}
            elif not ready:
                send(dict(jsonrpc='2.0',id=request['id'],error=dict(code=-32002,message='Initialize first')))
                continue
            elif method=='tools/list':result={'tools':tool_api.tools()}
            elif method=='tools/call':
                try:
                    value=tool_api.call(root,params.get('name'),params.get('arguments'))
                    result=dict(content=[dict(type='text',text=canonical(value))],structuredContent=value,
                                isError=value.get('code') in (1,2))
                except (Reject,ValueError,KeyError,TypeError,OSError) as exc:
                    result=dict(content=[dict(type='text',text=str(exc))],isError=True)
            else:
                send(dict(jsonrpc='2.0',id=request['id'],error=dict(code=-32601,message='Method not found')))
                continue
            send(dict(jsonrpc='2.0',id=request['id'],result=result))
        except (ValueError,TypeError) as exc:
            send(dict(jsonrpc='2.0',id=None if request is None else request.get('id'),error=dict(code=-32700,message='Invalid JSON-RPC: '+str(exc))))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--project-root',required=True)
    args=parser.parse_args()
    root=Path(args.project_root).resolve()
    if not root.is_dir():
        parser.error('project root does not exist')
    sys.stdin.reconfigure(encoding='utf8')
    sys.stdout.reconfigure(encoding='utf8')
    serve(root,sys.stdin,sys.stdout)


if __name__=='__main__':main()
