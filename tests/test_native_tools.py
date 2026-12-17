import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from test_m1 import Project
from core import tool_api

ROOT=Path(__file__).resolve().parents[1]


def test_five_structured_tools():
    tools=tool_api.tools()
    assert {x['name'] for x in tools}=={'hpp_start','hpp_input','hpp_plan','hpp_work','hpp_review'}
    assert all(x['inputSchema']['additionalProperties'] is False for x in tools)


def test_native_arguments_keep_raw_text_and_enforce_check(tmp_path):
    root=tmp_path/'project'
    root.mkdir()
    def call(action,operation,payload=None,**kw):
        return tool_api.call(root,'hpp_'+action,dict(operation=operation,turn_id='turn1',**({'payload':payload} if payload is not None else {}),**kw))
    call('start','init')
    raw='  P01\r\n'+str(root/'should-not-exist')+' $(echo example)'
    call('input','capture',dict(input_id='U1',raw_text=raw,source_ref='tool test'))
    assert call('start','query',query='input',id='U1')['data']['items'][0]['raw_text']==raw
    assert not (root/'should-not-exist').exists()
    call('plan','rules',{'rules':[dict(rule_id='R1',rule_rev=1,content='P01',source_type='EXTRACTED',sources=['U1'],confirm_source='U1')]})
    helper=Project(root)
    call('plan','approve',helper.plan(),source='U1')
    call('input','dispose',dict(input_id='U1',disposition_type='applied',reason='planned',refs=[dict(plan_version='V1')]))
    (root/'T1.txt').write_text('P00')
    call('work','submit',dict(work='file'),task_id='T1')
    result=call('work','check',task_id='T1')
    assert result['code']==2 and result['data']['state']=='not_verified'
    (root/'T1.txt').write_text('P01')
    call('work','submit',dict(work='fixed'),task_id='T1')
    assert call('work','check',task_id='T1')['data']['state']=='verified'
    assert call('review','query')['data']['project_acceptance']['status']=='WAITING_HUMAN'


def test_bad_tool_arguments_do_not_create_project(tmp_path):
    for args in [dict(operation='query',turn_id='t',project_root='/other'),dict(operation='query'),dict(operation='query',turn_id='t',limit=True)]:
        with pytest.raises(Exception):tool_api.call(tmp_path,'hpp_start',args)
    assert not (tmp_path/'.hpp').exists()


def test_stdio_handshake_and_real_call(tmp_path):
    requests=[{'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-06-18'}},
              {'jsonrpc':'2.0','method':'notifications/initialized'},
              {'jsonrpc':'2.0','id':2,'method':'tools/list'},
              {'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'hpp_start','arguments':{'operation':'query','turn_id':'t'}}},
              {'jsonrpc':'2.0','id':4,'method':'tools/call','params':{'name':'hpp_start','arguments':{'operation':'init','turn_id':'t'}}},
              {'jsonrpc':'2.0','id':5,'method':'tools/call','params':{'name':'hpp_input','arguments':{'operation':'capture','turn_id':'t','payload':{'raw_text':'中文原话','source_ref':'mcp'}}}},
              {'jsonrpc':'2.0','id':6,'method':'tools/call','params':{'name':'hpp_review','arguments':{'operation':'query','turn_id':'t'}}}]
    data='\n'.join(json.dumps(x,ensure_ascii=False) for x in requests)+'\n'
    p=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'core/mcp_server.py'),'--project-root',str(tmp_path)],input=data.encode(),capture_output=True,check=True)
    assert not p.stderr
    result=[json.loads(line) for line in p.stdout.decode().splitlines()]
    assert len(result)==6 and len(result[1]['result']['tools'])==5
    assert result[2]['result']['structuredContent']['data']['status']=='uninitialized'
    assert result[-1]['result']['isError'] is True
    assert result[-1]['result']['structuredContent']['data']['project_acceptance']['status']=='GATES_BLOCKED'


def test_mcp_registration_generation_has_no_side_effects(tmp_path):
    for fmt in ['json','codex']:
        p=subprocess.run([sys.executable,'-X','utf8',str(ROOT/'hooks/mcp_config.py'),'--project-root',str(tmp_path),'--format',fmt],capture_output=True,check=True)
        assert b'mcp' in p.stdout
    assert not list(tmp_path.iterdir())
