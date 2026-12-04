import json,sys,collections
def load(run): return {json.loads(l)['id']:json.loads(l) for l in open(f'out/{run}/questions_run.jsonl')}
new,old,gold=sys.argv[1:4]
a,b=load(new),load(old)
g={json.loads(l)['id']:json.loads(l) for l in open(f'eval/{gold}/questions.jsonl')}
def tl(x):
    ans=[r for i,r in x.items() if not g[i].get('unanswerable')]; dec=[r for i,r in x.items() if g[i].get('unanswerable')]
    c=collections.Counter(r['verdict'] for r in ans)
    return sum(r['verdict']=='right' for r in ans),len(ans),c['wrong'],c['abstain'],sum(r['verdict']=='right' for r in dec),len(dec)
print(new,'right %d/%d wrong %d abstain %d decoys %d/%d'%tl(a)); print(old,'right %d/%d wrong %d abstain %d decoys %d/%d'%tl(b))
st=collections.defaultdict(lambda:[0,0])
for i,r in a.items():
    if not g[i].get('unanswerable'): st[g[i]['stratum']][1]+=1; st[g[i]['stratum']][0]+=r['verdict']=='right'
print(dict(st))
for i in a:
    if a[i]['verdict']!=b[i]['verdict']:
        lp=a[i].get('loop') or {}
        print(' ',i,b[i]['verdict'],'->',a[i]['verdict'],'|',g[i]['question'][:60],'| got',(a[i].get('spoken') or '')[:80].replace('\n',' '),'| loop',str(lp)[:90])
