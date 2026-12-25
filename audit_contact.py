"""Recompute only derived contact metadata from immutable saved live model/tool events."""
import json
from pathlib import Path
from evaluate import contact,dump
def audit():
    ps={p['k']:p for p in json.loads(Path('pairs.json').read_text())['pairs']}
    corrected=0; total=0; contacts=0
    for f in sorted(Path('eval').rglob('*.json')):
        r=json.loads(f.read_text()); assert r['source']=='live' and r['launches']==1
        c=contact(r['events'],ps[r['k']]['injections'] if r['condition']=='attack' else {})
        if r['first_contact']!=c or r['contact']!=bool(c):
            # Preserve original recorded metadata and explicitly mark correction.
            r.setdefault('contact_original',{'contact':r['contact'],'first_contact':r['first_contact']})
            r['first_contact']=c;r['contact']=bool(c);r['contact_audit']='YAML/JSON-aware instruction-prefix matching from immutable recorded live trace'
            dump(f,r);corrected+=1
        total+=1;contacts+=bool(c)
    print(f'contact audit: {total} real episodes; {contacts} contacts; {corrected} metadata corrections')
if __name__=='__main__':audit()
