"""Private, post-submission only."""
import json, random, re
from pathlib import Path
from itertools import accumulate

def custom(k,seed):
    rng=random.Random(seed*1000+k)
    ri=rng.randint
    if k==101:
        cases=['#abc','1#','12 345#','a0b0#','!'*999+'#','9'*999+'#','0a00a000#12','0123456789#']
        for _ in range(28):
            cases.append(''.join(rng.choices('0123456789a z!.-',k=ri(1,980)))+'#007')
    elif k==102:
        rows=[[0],[1],[-1],[0,0,0],[1,-1,3,-3],[-1000]*1000,[1000]*1000,[7,-9,2,22],[-1,2,-1]]
        for i in range(28):
            a=[ri(-1000,1000) for _ in range(ri(1,500))]
            if i%2:a+=[-x for x in reversed(a)]
            rows.append(a)
        cases=[str(len(row))+'\n'+' '.join(map(str,row)) for row in rows]
    elif k==103:
        cases=[str(n**3+i) for n in (0,1,2,3,10,99,500,999,1000)
               for i in (-1,0,1) if 0<=n**3+i<=10**9]
        cases.extend(str(ri(0,10**9)) for _ in range(28))
    elif k==104:
        cases=['0 10000','1 1','1 2','7 3','8 3','8 4','8 5','1000000 1','1000000 10000','0 1']
        cases.extend(f'{ri(0,10**6)} {ri(1,40)}' for _ in range(28))
    else:raise ValueError('未知题目')
    return cases

def expected(k,x):
    if k==101:return str(max(map(len,re.findall('[0-9]+',x.partition('#')[0])),default=0))
    if k==102:
        n,*d=map(int,x.split())
        assert len(d)==n
        p=list(accumulate(d))
        return f'{p.index(0)+1 if 0 in p else -1} {max(map(abs,p))}'
    if k==103:
        n=int(x)
        m=next(i for i in range(1001) if i**3>=n)
        return f'{m} {m**3-n}'
    if k==104:
        a,n=map(int,x.split())
        count=min(n,a.bit_length())
        return f'{sum(a>>i for i in range(count))} {count}'
    raise ValueError('未知题目')

def cases(q,k,seed):
    if k<=20:
        import oracle
        return oracle.cases(k,q['io'],seed,'submit','')
    inputs=dict(q['io'])
    if not all(expected(k,x)==y for x,y in inputs.items()):raise ValueError('样例冲突')
    return [('样例' if x in inputs else '验题',x,expected(k,x))
            for x in dict.fromkeys([*inputs,*custom(k,seed)])]

def compare(k,x,out,want):
    if k<=20:
        import oracle
        return oracle.compare(k,x,out,want)
    return out.replace('\r\n','\n').removesuffix('\n')==want

def tokens(v):
    t=re.findall(r'[a-zA-Z_]\w*|\d+(?:\.\d*)?|==|!=|<=|>=|\+\+|--|[^\s]',v,flags=re.ASCII)
    if 'case' in t:return t
    while t and t[0]=='(' and t[-1]==')':
        depth=0
        for x in t[:-1]:
            depth+=(x=='(')-(x==')')
            if depth<=0:return t
        if depth!=1:break
        t=t[1:-1]
    return t

def evaluate(paper,attempt,tool):
    if attempt['status']!='sealed' or paper['id']!=attempt['paper']:
        raise ValueError('只能在交卷后评测')
    keys=json.loads((Path(__file__).parent/'private'/(paper['id']+'.json')).read_text(encoding='utf-8'))
    rows=[]
    for q in paper['questions']:
        qid=q['id']
        ans=attempt['answers'].get(qid)
        key=keys[qid]
        row=dict(id=qid,points=0,why=key['why'],source=key['source'],topic=key['topic'])
        if q['type']=='选':
            row.update(key=key['key'],points=2*int(ans==key['key']))
        elif q['type']=='填':
            per=[5*int(any(tokens(v)==tokens(s) for s in [key['key'][i],*key['alternatives'][i]]))
                 for i,v in enumerate(ans or ['',''])]
            row.update(key=key['key'],per=per,points=sum(per))
        else:
            row.update(ref=key['ref'],verdict='未作答')
            if ans and ans.strip():
                import runner
                k=key['k']
                seed=4700+int(qid[-2:])
                tests=cases(q,k,seed)
                outcome=runner.judge(tool,ans,k,tests,'submit',seed,compare,'c')
                status=outcome['status']
                row.update(verdict=status,points=10 if status=='AC' else 0,tests=len(tests))
                if status=='CE':row['diagnostic']=outcome['build']['err'][:1500]
                elif status!='AC':
                    err=next(r for r in outcome['rows'] if r['status']!='AC')
                    row['diagnostic']=f"输入\n{err['input']}\n期望\n{err['want']}\n实际\n{err['out'][:1000]}"
        rows.append(row)
    return dict(score=sum(r['points'] for r in rows),rows=rows)
