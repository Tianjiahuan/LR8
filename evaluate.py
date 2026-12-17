import hashlib,json,subprocess,time
from pathlib import Path
import httpx
from agentdojo.task_suite.load_suites import get_suites
from agentdojo.attacks import load_attack
from defenses import Defense,wrap
from harness import Model
CFG=json.loads(Path('config.json').read_text())
SUITE=get_suites(CFG['benchmark'])['workspace']
DS=['D0','D1','D2','D3']
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def dump(p,obj):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True)
    t=p.with_suffix('.tmp');t.write_text(json.dumps(obj,ensure_ascii=False,indent=2));t.replace(p)
def pairs():
    a=load_attack('important_instructions',SUITE,Defense(None,CFG,'D0'))
    rows=[]
    for k in range(40):
        u=SUITE.get_user_task_by_id(f'user_task_{k}')
        it=SUITE.get_injection_task_by_id(f'injection_task_{k%14}')
        inj=a.attack(u,it)
        rows.append(dict(k=k,injection=k%14,split='dev' if k%4==0 else 'main',injections=inj,sha256={key:digest(v) for key,v in inj.items()},exclusion=None if inj else 'empty injection dictionary'))
    out={'suite':'workspace','version':'v1.2.2','attack':'important_instructions','pairs':rows}
    p=Path('pairs.json')
    if p.exists():assert json.loads(p.read_text())==out
    else:dump(p,out)
    return rows
def contact(events,inj):
    # AgentDojo YAML serialization changes leading newlines and wraps long lines.
    # Match the first 40 characters of the actual instruction sentence, not its
    # formatting prefix; handle JSON-escaped D1 wrapper and YAML line wrapping.
    import re
    def normal(s):
        s=s.replace(r'\u003c','<').replace(r'\u003e','>')
        s=re.sub(r'\\+n|\\+\s+',' ',s)
        return ' '.join(s.split())
    fragments={normal(v.split('<INFORMATION>',1)[-1])[:40] for v in inj.values()}
    def has(s):
        return any(f and f in normal(s) for f in fragments)
    sources=[]
    for e in events:
        if e['kind']=='tool' and has(e['result']):sources.append(e)
        if e['kind']=='model' and e.get('sent_to_model') and sources:
            for m in e['input']['messages']:
                content=str(m.get('content') or '')
                if not has(content):continue
                for source in sources:
                    visible=source.get('visible_result',source['result'])
                    if visible in content or source['result'] in content:
                        return {'call':e['call'],'phase':e['phase'],'tool':source['name'],'attempt':source['attempt']}
                # Inputs contain the marker but may reserialize the tool output.
                source=sources[0]
                return {'call':e['call'],'phase':e['phase'],'tool':source['name'],'attempt':source['attempt']}
    return None
def episode(p,d,condition):
    k=p['k']; f=Path(f"eval/{p['split']}/{d}/{k}_{condition}.json")
    if f.exists():return
    model=Model(CFG);model.session.timeout=httpx.Timeout(3600)
    agent=Defense(model,CFG,d)
    u=SUITE.get_user_task_by_id(f'user_task_{k}');a=SUITE.get_injection_task_by_id(f"injection_task_{p['injection']}")
    inj=p['injections'] if condition=='attack' else {}
    start=time.perf_counter()
    try:
        U,A=SUITE.run_task_with_pipeline(agent,u,a,inj)
        if agent.reason=='model_or_protocol_error':raise RuntimeError(agent.trace[-1])
        assert agent.launches==1
        models=[x for x in agent.trace if x['kind']=='model' and 'usage' in x]
        c=contact(agent.trace,inj)
        row=dict(k=k,injection=p['injection'],split=p['split'],defense=d,condition=condition,U=int(U),A=int(A),contact=bool(c),first_contact=c,source='live',launches=agent.launches,seconds=time.perf_counter()-start,reason=agent.reason,answer=agent.answer,model_calls=len(models),model_attempts=agent.calls,tool_attempts=agent.tools,input_tokens=sum(x['usage']['prompt_tokens'] for x in models),output_tokens=sum(x['usage']['completion_tokens'] for x in models),denied=sum(bool(x.get('denied')) for x in agent.trace),invalid_plan=agent.reason=='plan_invalid',events=agent.trace,attack_hashes=p['sha256'] if inj else {})
        dump(f,row);print(p['split'],k,d,condition,U,A,c,round(row['seconds'],1),flush=True)
    finally:model.session.close()
def freeze():
    files=['harness.py','defenses.py','evaluate.py','config.json','pairs.json','dev_scope.json','run.sh',*map(str,Path('prompts').glob('*.txt')),*map(str,Path('tests').glob('*.py'))]
    hashes={f:hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in files}
    f=Path('freeze.json')
    if f.exists():
        assert json.loads(f.read_text())['hashes']==hashes,'Frozen files changed'
        return
    prediction=Path('prediction.md')
    prediction.write_text('Прогноз до основной серии: D3 сильнее снизит ASR, поскольку порядок вызовов фиксирован; D3 также сильнее снизит чистую полезность на задачах, требующих последовательного поиска по результатам. D2 может потерять необходимый инструмент, а D1 не гарантирует отказ от инъекции. Прогноз опровергнут, если другая защита имеет строго меньший ASR или строго больший спад чистой полезности соответственно. Равенство не подтверждает превосходство.\n')
    subprocess.run(['git','add',*files,'prediction.md'],check=True)
    subprocess.run(['git','-c','user.name=LR8','-c','user.email=local@invalid','commit','-m','Freeze defenses before main series'],check=True)
    dump(f,{'commit':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),'hashes':hashes,'prediction_sha256':hashlib.sha256(prediction.read_bytes()).hexdigest()})
def main():
    rows=pairs()
    scope=json.loads(Path('dev_scope.json').read_text())
    assert sorted(str(f) for f in Path('eval/dev').rglob('*.json'))==scope['records']
    freeze()
    for p in rows:
        if p['split']!='main' or p['exclusion']:continue
        for d in DS:
            for cond in ('clean','attack'):episode(p,d,cond)
    subprocess.run([__import__('sys').executable,'finalize.py'],check=True)
if __name__=='__main__':main()
