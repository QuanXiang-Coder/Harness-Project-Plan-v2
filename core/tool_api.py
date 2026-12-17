"""Native structured tool arguments mapped to the bundled engine, without shell commands."""
import json
import subprocess
import sys
from pathlib import Path

from .common import Reject, canonical, require, text
from .hpp import OPERATIONS

CLI=Path(__file__).with_name('hpp.py')
DESCRIPTIONS={
    'start':'Read current project facts, inspect drift, query records, or explicitly initialize/migrate/rebuild. Default query is physically read-only.',
    'input':'Save exact user wording, disposition with a reason and references, resolve a decision, or append a concise reply. Does not perform business work.',
    'plan':'Validate or approve a versioned plan, add scoped rules, or activate a prior plan. Approval requires a real source reference.',
    'work':'Begin or submit an artifact, run frozen checks, block a branch, unlock repeated failure, or recover an interrupted attempt. Submission is not verification.',
    'review':'Inspect turn/task/project gates, submit a model review, request or verify human acceptance, or preview/save navigation summaries. A model cannot claim human identity.'}


def payload_schema(action):
    string={'type':'string'}
    strings={'type':'array','items':string}
    rule_pair={'type':'array','items':{},'minItems':2,'maxItems':2}
    pairs={'type':'array','items':rule_pair}
    if action=='start':
        props={k:string for k in ['source_db','backup_dir']}
    elif action=='input':
        props={k:string for k in ['raw_text','source_ref','input_id','disposition_type','reason','decision_id','resolution','source','dissent_note','question','reply_summary','input_ref','rule_action']}
        props.update(redacted={'type':'boolean'},refs={'type':'array','items':{'type':'object'}},blocks=strings,options=strings,
                     actions_and_checks={'type':'array','items':{'type':'object'}})
    elif action=='plan':
        criterion=dict(type='object',properties=dict(id=string,description=string,kind={'enum':['command','human']},
            command=strings,expected={'type':'object'},watch=strings,rules=pairs),required=['id','description','kind','expected','watch','rules'])
        item=dict(type='object',properties=dict(id=string,parent_id=string,kind={'enum':['plan','task','gate']},
            title=string,objective=string,required={'type':'boolean'},order={'type':'integer'},rules=pairs,
            criteria={'type':'array','items':criterion}),required=['id','kind','title','objective'])
        props=dict(version_id=string,goal=string,non_goals=strings,items={'type':'array','items':item},
            edges={'type':'array','items':{'type':'object','properties':{'dependent':string,'prerequisite':string,
                'type':{'enum':['artifact_dep','verify_dep','order_only']}},'required':['dependent','prerequisite','type']}},
            rules={'type':'array','items':{'type':'object','properties':{'rule_id':string,'rule_rev':{'type':'integer','minimum':1},
                'content':string,'source_type':{'enum':['EXTRACTED','INFERRED']},'sources':strings,'confirm_source':string,
                'scope':{'type':'object'},'aliases':strings,'keyword':string,'relation':{'type':'object'}},
                'required':['rule_id','rule_rev','content','source_type']}})
    elif action=='work':
        props={k:string for k in ['work','question','run_id','reason','input_id','task_id','plan_version']}
        props.update(options=strings,blocks=strings)
    else:
        props={k:string for k in ['review_id','task_id','gap_report','source_digest','project_id','subject_digest','nonce','action','issuer','actor','role','signature']}
        props.update(evidence_ids=strings,comparison={'type':'array','items':{'type':'object'}},
                     summaries={'type':'array','items':{'type':'object','properties':{'rule_id':string,'rule_rev':{'type':'integer'},'summary':string},'required':['rule_id','rule_rev','summary']}},
                     issued_at={'type':'number'},expires_at={'type':'number'},reviewer_source={})
    return dict(type='object',properties=props,additionalProperties=False,
                description='Operation-specific structured data. The bundled engine validates required fields, references and state transitions.')


def tools():
    result=[]
    for action,operations in OPERATIONS.items():
        props={
            'operation':{'type':'string','enum':list(operations)},
            'turn_id':{'type':'string','minLength':1,'description':'Stable host turn reference. Use the same ID throughout the current user turn.'},
            'payload':payload_schema(action),
            'task_id':{'type':'string'},'query':{'type':'string'},'id':{'type':'string'},'text':{'type':'string'},
            'source':{'type':'string'},'request_id':{'type':'string'},'expect_rev':{'type':'integer','minimum':0},
            'plan_version':{'type':'string'},'ack_rules':{'type':'string'},'reason':{'type':'string'},
            'mode':{'type':'string','enum':['ASK_USER','BLOCKED','PLAN_DISCUSS','WORK_DONE']},
            'rule_budget':{'type':'integer','minimum':1},'timeout':{'type':'number','minimum':0.01,'maximum':600},
            'limit':{'type':'integer','minimum':1,'maximum':100},'page':{'type':'integer','minimum':0}}
        result.append(dict(name='hpp_'+action,title='HPP '+action,description=DESCRIPTIONS[action],
            inputSchema=dict(type='object',properties=props,required=['operation','turn_id'],additionalProperties=False),
            annotations=dict(readOnlyHint=False,destructiveHint=action in ('plan','work','input','review'),
                             idempotentHint=False,openWorldHint=False)))
    return result


def call(root,name,args):
    known={t['name']:t for t in tools()}
    require(name in known and isinstance(args,dict),'unknown tool or invalid arguments')
    schema=known[name]['inputSchema']
    require(not set(args)-set(schema['properties']),'unknown argument; project root is fixed by host registration')
    for key in schema['required']:
        require(text(args.get(key)),'missing '+key)
    for key,value in args.items():
        spec=schema['properties'][key]
        typ=spec['type']
        good=(isinstance(value,str) if typ=='string' else isinstance(value,dict) if typ=='object' else
              isinstance(value,int) and not isinstance(value,bool) if typ=='integer' else
              isinstance(value,(int,float)) and not isinstance(value,bool))
        require(good,'invalid type: '+key)
        if 'enum' in spec: require(value in spec['enum'],'invalid '+key)
        if 'minimum' in spec: require(value>=spec['minimum'],'too small: '+key)
        if 'maximum' in spec: require(value<=spec['maximum'],'too large: '+key)
    action=name[4:]
    op=args['operation']
    require(op in OPERATIONS[action],'invalid operation')
    data=args.get('payload',{})
    command=[sys.executable,'-X','utf8',str(CLI),action,'--project-root',str(root),'--turn-id',args['turn_id']]
    for key in ['request_id','expect_rev','plan_version','ack_rules','reason','rule_budget','timeout','limit','page','mode']:
        if key in args: command += ['--'+key.replace('_','-'),str(args[key])]
    if 'task_id' in args: command += ['--task',args['task_id']]
    body=None
    if op=='query':
        for key in ['query','id','text']:
            if key in args:command+=['--'+key,args[key]]
    elif op in ['init','rebuild-views','begin','unlock','turn-end']:
        command += ['--'+op]
    elif op=='capture':
        require(text(data.get('raw_text')) and text(data.get('source_ref')),'capture requires raw_text and source_ref')
        require(set(data)<= {'raw_text','source_ref','input_id','redacted'},'unknown capture payload field')
        command += ['--file','-','--source',data['source_ref']]
        if data.get('input_id'):command+=['--id',data['input_id']]
        if data.get('redacted'):command+=['--redacted']
        body=data['raw_text'].encode('utf8')
    elif op=='migrate':
        require(text(data.get('source_db')) and text(data.get('backup_dir')),'migration needs source_db and backup_dir')
        command += ['--migrate',data['source_db'],'--backup-dir',data['backup_dir']]
    elif op=='activate':
        require(text(data.get('version_id')) and text(args.get('source')),'activation needs version_id and source')
        command+=['--activate',data['version_id']]
    elif op=='request-human':
        require(text(data.get('review_id')),'review_id required')
        command+=['--request-human','--review-id',data['review_id']]
    elif op=='reply':
        require(text(data.get('reply_summary')) and text(data.get('input_ref')),'summary and input_ref required')
        command+=['--reply-summary',data['reply_summary'],'--input-ref',data['input_ref'],'--file','-']
        body=canonical(dict(actions_and_checks=data.get('actions_and_checks',[]))).encode('utf8')
    elif op=='compact-preview':command+=['--compact']
    elif op=='check' and action=='work':command+=['--check']
    else:
        flag={'resolve':'resolve-decision'}.get(op,op)
        command += ['--'+flag,'-']
        body=canonical(data).encode('utf8')
    if args.get('source'):command+=['--source',args['source']]
    # The model never supplies executable CLI strings. Only frozen work checks execute commands.
    proc=subprocess.run(command,input=body,capture_output=True)
    result=json.loads(proc.stdout.decode('utf8'))
    require(result.get('protocol')=='hpp/2' and result.get('code')==proc.returncode,'engine protocol mismatch')
    return result
