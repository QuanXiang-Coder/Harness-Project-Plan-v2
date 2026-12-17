"""M2 changes must preserve M1 facts, gates and portable operation."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

import pytest
import test_m1
from test_m1 import Project

ROOT=Path(__file__).resolve().parents[1]
ADAPTER=ROOT/'hooks/adapter.py'


@pytest.fixture
def project(tmp_path):
    p=tmp_path/'业务目录'
    p.mkdir()
    return Project(p)


def hook(project,host,event,ok=0):
    r=subprocess.run([sys.executable,'-X','utf8',str(ADAPTER),'--host',host],
        input=json.dumps(event,ensure_ascii=False).encode('utf8'),capture_output=True,env=project.env)
    assert r.returncode==ok,(r.stdout,r.stderr)
    if ok==0:
        assert not r.stderr,r.stderr
    else:
        assert r.stderr
    return json.loads(r.stdout) if r.stdout else {},r.stderr


def state_snapshot(project):
    return {p.name:(p.stat().st_mtime_ns,p.read_bytes()) for p in (project.root/'.hpp').iterdir() if p.is_file()}


def test_compact_preview_is_readonly(project):
    project.setup()
    before=state_snapshot(project)
    preview=project.call('review','--compact','--dry-run')['data']
    assert preview['authoritative'] is False and len(preview['summaries'])==1
    assert before==state_snapshot(project)


def test_compact_keeps_original_constraints_and_evidence(project):
    project.setup()
    project.verify()
    rules=project.sql('SELECT * FROM rule_revisions')
    proof=project.sql('SELECT * FROM evidence')
    p=project.call('review','--compact')['data']
    project.call('review','--compact','@',data=dict(source_digest=p['source_digest'],summaries=p['summaries']))
    assert project.sql('SELECT * FROM rule_revisions')==rules
    assert project.sql('SELECT * FROM evidence')==proof
    assert project.call('review',ok=False)['data']['project_acceptance']['status']=='WAITING_HUMAN'
    glossary=(project.root/'.hpp/GLOSSARY.md').read_text(encoding='utf8')
    assert '<details>' in glossary and 'value P01' in glossary
    assert project.call('start','--query','summary')['data']['status']=='current'


@pytest.mark.parametrize('bad',['omit','unknown','duplicate','scope','stale'])
def test_bad_summaries_rejected(project,bad):
    project.setup()
    p=project.call('review','--compact')['data']
    data=dict(source_digest=p['source_digest'],summaries=p['summaries'])
    if bad=='omit':data['summaries']=[]
    if bad=='unknown':data['summaries'][0]['rule_rev']=99
    if bad=='duplicate':data['summaries']*=2
    if bad=='scope':data['summaries'][0]['scope']={'global':False}
    if bad=='stale':data['source_digest']='old'
    project.call('review','--compact','@',data=data,ok=False)
    assert not project.sql("SELECT * FROM events WHERE event_type='rules_compacted'")


def test_compact_invalidated_by_rule_change_and_preserves_archive(project):
    project.setup()
    p=project.call('review','--compact')['data']
    project.call('review','--compact','@',data=dict(source_digest=p['source_digest'],summaries=p['summaries']))
    project.rules('R1',2,relation=dict(type='REPLACES',target_id='R1',target_rev=1))
    assert project.call('start','--query','summary')['data']['status']=='stale'
    assert len(project.sql('SELECT * FROM rule_revisions'))==2
    p=project.call('review','--compact')['data']
    assert p['archive_index'][0]['rule_rev']==1
    project.call('review','--compact','@',data=dict(source_digest=p['source_digest'],summaries=p['summaries']))
    assert '废止规则归档索引' in (project.root/'.hpp/GLOSSARY.md').read_text(encoding='utf8')


def test_exception_pair_is_visible_after_compaction(project):
    project.setup()
    project.rules('EX',content='北京例外，保留编号',scope={'task_ids':['T1']},relation=dict(type='EXCEPTS',target_id='R1',target_rev=1))
    p=project.call('review','--compact')['data']
    project.call('review','--compact','@',data=dict(source_digest=p['source_digest'],summaries=p['summaries']))
    rules=project.call('start','--query','task','--id','T1')['data']['rule_ids']
    assert rules==[['EX',1],['R1',1]]
    glossary=(project.root/'.hpp/GLOSSARY.md').read_text(encoding='utf8')
    assert '北京例外' in glossary and 'EXCEPTS' in glossary and 'task_ids' in glossary


@pytest.mark.parametrize('host',['claude','codex'])
def test_hook_capture_stop_does_not_close_project(project,host):
    project.call('start','--init')
    raw='  编号 P01\r\n保留原文。  '
    event=dict(cwd=str(project.root),session_id='s1',turn_id='host-turn',hook_event_name='UserPromptSubmit',prompt=raw)
    out,_=hook(project,host,event)
    context=json.loads(out['hookSpecificOutput']['additionalContext'])
    assert project.sql('SELECT raw_text,status FROM inputs')[0]==dict(raw_text=raw,status='captured')
    assert context['input_status']=='captured'
    stop=dict(cwd=str(project.root),session_id='s1',turn_id='host-turn',hook_event_name='Stop',last_assistant_message='请确认编号用途')
    hook(project,host,stop)
    n=len(project.sql("SELECT * FROM events WHERE event_type='turn_summary'"))
    hook(project,host,stop)
    assert n==len(project.sql("SELECT * FROM events WHERE event_type='turn_summary'"))==1
    assert not project.sql('SELECT * FROM acceptances')
    assert project.call('review',ok=False)['data']['project_acceptance']['gates']
    assert project.sql('SELECT reply_summary FROM events WHERE event_type=\'turn_summary\'')[0]['reply_summary']=='请确认编号用途'


def test_codex_capture_retry_and_real_repeated_prompt(project):
    project.call('start','--init')
    e=dict(cwd=str(project.root),session_id='s1',turn_id='1',hook_event_name='UserPromptSubmit',prompt='same')
    hook(project,'codex',e)
    hook(project,'codex',e)
    assert len(project.sql('SELECT * FROM inputs'))==1
    e['turn_id']='2'
    hook(project,'codex',e)
    assert len(project.sql('SELECT * FROM inputs'))==2


def test_claude_without_turn_id_keeps_real_repeated_prompts(project):
    project.call('start','--init')
    e=dict(cwd=str(project.root),session_id='s1',hook_event_name='UserPromptSubmit',prompt='继续')
    hook(project,'claude',e)
    hook(project,'claude',e)
    assert len(project.sql('SELECT * FROM inputs'))==2
    hook(project,'claude',dict(cwd=str(project.root),session_id='s1',hook_event_name='Stop'))


def test_hook_uninitialized_never_initializes(project):
    hook(project,'codex',dict(cwd=str(project.root),session_id='s',turn_id='1',hook_event_name='UserPromptSubmit',prompt='hello'))
    assert not (project.root/'.hpp').exists()


def test_hook_failed_capture_blocks_prompt(project):
    project.call('start','--init')
    _,error=hook(project,'codex',dict(cwd=str(project.root),session_id='s',hook_event_name='UserPromptSubmit'),ok=2)
    assert error and not project.sql('SELECT * FROM inputs')


def test_hook_pending_write_blocks_once_then_warns(project):
    project.call('start','--init')
    e=dict(cwd=str(project.root),session_id='s1',turn_id='1',hook_event_name='UserPromptSubmit',prompt='讨论')
    out,_=hook(project,'codex',e)
    turn=json.loads(out['hookSpecificOutput']['additionalContext'])['hpp_turn_id']
    with sqlite3.connect(project.root/'.hpp/state.db') as d:
        d.execute("INSERT INTO runs VALUES('hanging',?,'agent','model','now',NULL,'running','hang','digest',NULL)",(turn,))
    d.close()
    stop=dict(cwd=str(project.root),session_id='s1',turn_id='1',hook_event_name='Stop')
    hook(project,'codex',stop,ok=2)
    stop['stop_hook_active']=True
    out,_=hook(project,'codex',stop)
    assert 'systemMessage' in out


def test_host_configuration_is_static_and_not_installed(tmp_path):
    before=set(tmp_path.iterdir())
    for host in ['claude','codex']:
        r=subprocess.run([sys.executable,'-X','utf8',str(ADAPTER),'--host',host,'--print-config'],capture_output=True,cwd=tmp_path,check=True)
        config=json.loads(r.stdout)
        assert set(config['hooks'])=={'UserPromptSubmit','Stop'}
        assert all('adapter.py' in config['hooks'][event][0]['hooks'][0]['command'] for event in config['hooks'])
    assert set(tmp_path.iterdir())==before


def test_generated_command_can_receive_host_stdin(project):
    r=subprocess.run([sys.executable,'-X','utf8',str(ADAPTER),'--host','codex','--print-config'],capture_output=True,check=True)
    command=json.loads(r.stdout)['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
    event=dict(cwd=str(project.root),session_id='config-test',turn_id='1',hook_event_name='UserPromptSubmit',prompt='hello')
    r=subprocess.run(command,shell=True,input=json.dumps(event).encode('utf8'),capture_output=True,timeout=15)
    assert r.returncode==0,(r.stdout,r.stderr)
    assert 'systemMessage' in json.loads(r.stdout.decode('utf-8-sig'))


def test_compaction_does_not_invalidate_actual_human_acceptance(project,tmp_path):
    project.setup()
    project.verify()
    receipt,_,_=project.human(tmp_path,project.model_review())
    project.call('review','--accept','@',data=receipt)
    p=project.call('review','--compact')['data']
    project.call('review','--compact','@',data=dict(source_digest=p['source_digest'],summaries=p['summaries']))
    assert project.call('review')['data']['project_acceptance']['status']=='ACCEPTED'


def test_runtime_allowlist_and_real_flow(project,tmp_path,monkeypatch):
    spec=importlib.util.spec_from_file_location('builder',ROOT/'tools/build_runtime.py')
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    artifact=tmp_path/'runtime.zip'
    module.build(artifact)
    with zipfile.ZipFile(artifact) as z:
        assert not z.testzip()
        names=z.namelist()
        assert not any('/tests/' in n or '/scripts/' in n or n.endswith(('.db','.pyc','demo.py','.gitignore')) for n in names)
        z.extractall(tmp_path/'install')
    install=tmp_path/'install/harness-project-plan'
    manifest=json.loads((install/'MANIFEST.json').read_text(encoding='utf8'))
    for name,digest in manifest['files'].items():
        assert hashlib.sha256((install/name).read_bytes()).hexdigest()==digest
    monkeypatch.setattr(test_m1,'CLI',install/'core/hpp.py')
    project.setup()
    project.verify()
    assert project.call('review',ok=False)['data']['project_acceptance']['status']=='WAITING_HUMAN'
    assert not list(install.glob('*.db')) and not (install/'.hpp').exists()
