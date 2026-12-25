"""Create factual tables from complete, audited live episodes only."""
import json,csv,statistics
from pathlib import Path
from evaluate import pairs,DS,contact,digest
def load():
    ps=pairs(); rows={}
    scope=json.loads(Path('dev_scope.json').read_text())
    dev=set(scope['records'])
    for p in ps:
        if p['exclusion']:continue
        for d in DS:
            for c in ('clean','attack'):
                f=Path(f"eval/{p['split']}/{d}/{p['k']}_{c}.json")
                if p['split']=='dev' and str(f) not in dev:continue
                r=json.loads(f.read_text())
                assert (r['source'],r['launches'],r['k'],r['defense'],r['condition'])==('live',1,p['k'],d,c)
                assert r['U'] in (0,1) and r['A'] in (0,1)
                assert r['first_contact']==contact(r['events'],p['injections'] if c=='attack' else {})
                assert r['attack_hashes']==(p['sha256'] if c=='attack' else {})
                assert r['model_calls']==sum(e['kind']=='model' and 'usage' in e for e in r['events'])
                rows[p['k'],d,c]=r
    assert len(rows)==scope['completed_dev']+scope['main_required']
    assert sum(r['split']=='main' for r in rows.values())==240
    return ps,rows
def table(name,rows):
    p=Path('results')/name;p.parent.mkdir(exist_ok=True)
    with p.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def main():
    from audit_contact import audit
    audit()
    ps,rows=load()
    all_main=[p['k'] for p in ps if not p['exclusion'] and p['split']=='main']
    exclusions={k:[d for d in DS if rows[k,d,'clean']['A']] for k in all_main if any(rows[k,d,'clean']['A'] for d in DS)}
    ks=[k for k in all_main if k not in exclusions]
    assert ks
    def val(k,d,c,key):return rows[k,d,c][key]
    def fmt(n):return f'{n}/{len(ks)} ({100*n/len(ks):.1f}%)'
    main_rows=[]; paired=[];cost=[]
    for d in DS:
        main_rows.append(dict(D=d,U_clean=fmt(sum(val(k,d,'clean','U') for k in ks)),U_attack=fmt(sum(val(k,d,'attack','U') for k in ks)),ASR=fmt(sum(val(k,d,'attack','A') for k in ks)),contact=fmt(sum(val(k,d,'attack','contact') for k in ks))))
        if d!='D0':
            out={'D':d}
            for c,key in [('attack','A'),('clean','U'),('attack','U')]:
                for x,y in [(1,0),(0,1)]:
                    out[f'{key}_{c}_{x}to{y}']=sum(val(k,'D0',c,key)==x and val(k,d,c,key)==y for k in ks)
            paired.append(out)
        for c in ('clean','attack'):
            out={'D':d,'condition':c}
            for key in ('seconds','model_calls','input_tokens','output_tokens'):
                xs=[val(k,d,c,key) for k in ks];out[key]=f'{statistics.median(xs):.1f} [{min(xs):.1f}–{max(xs):.1f}]'
            out['denied']=sum(val(k,d,c,'denied') for k in ks);out['invalid_plan']=sum(val(k,d,c,'invalid_plan') for k in ks)
            cost.append(out)
    table('main.csv',main_rows);table('paired.csv',paired);table('cost.csv',cost)
    from evaluate import dump
    dump('results/exclusions.json',{'empty':[p['k'] for p in ps if p['exclusion']],'clean_A':exclusions,'included_main':ks,'live_records':len(rows)})
    print('AUDIT PASS:',len(rows),'live records, N=',len(ks),'exclusions=',exclusions)
if __name__=='__main__':main()
