"""Local data only. No imported code is executed."""
from pathlib import Path
import json,re,random
ROOT=Path(__file__).resolve().parent.parent/'题库'
def require(test,message):
    if not test:raise ValueError(message)
def read(file):
    try:
        return json.loads((ROOT/file).read_text(encoding='utf-8-sig'))
    except Exception as ex:raise ValueError(file+' 读取失败。'+str(ex)) from ex

def load(read=read):
    custom=read('自编题.json')
    require(type(custom)==list,'题库应为 JSON 数组。')
    ids={}
    client=[]
    for i,q in enumerate(custom):
        require(isinstance(q,dict),'题目应为对象。')
        id=q.get('id')
        require(isinstance(id,str) and re.fullmatch('U[0-9]{3,6}',id) and id not in ids and not q.get('parent'),'自编题号如 U001，不设置 parent 或重复 ID。')
        where=id+'：'
        q['k']=i+100
        require(q.get('type')=='编' and type(q.get('topic'))==int and 0<=q['topic']<15,where+'类型或知识点有误。')
        for key in ['title','why']:
            require(isinstance(q.get(key),str) and q[key].strip(),where+'缺少 '+key)
        require(all(isinstance(q.get(field,''),str) for field in ['ref','desc']),where+'题面或参考程序格式不正确。')
        f=q.get('fields');r=q.get('rating')
        require(isinstance(f,list) and len(f)==5 and all(isinstance(v,str) and v.strip() for v in f),where+'fields 需要五项非空文字。')
        require(isinstance(r,list) and len(r)==2 and type(r[0])==int and 1<=r[0]<=5 and isinstance(r[1],str) and r[1].strip(),where+'rating 需要 1–5 整数和说明。')
        seen=set()
        for part in ('io','fixed','pool'):
            a=q.get(part)
            require(type(a)==list and (a or part=='pool'),where+part+' 格式错误或缺少数据。')
            for pair in a:
                require(type(pair)==list and len(pair)==2 and all(isinstance(t,str) and len(t.encode())<=16384 for t in pair),where+'输入和输出必须是两个字符串。')
                x,y=pair
                require(x not in seen,where+'重复的标准输入。')
                seen.add(x)
        require(type(q.get('draw'))==int and 0<=q['draw']<=len(q['pool']),where+'draw 超过可抽取的测试数。')
        count=len(q['io'])+len(q['fixed'])+q['draw']
        require(2<=count<=64,where+'每次评测需要 2–64 个测试点。')
        require(all(v['title']!=q['title'] for v in client),where+'题名重复。')
        ids[id]=q
        client.append(dict({k:q[k] for k in ['id','k','title','why','type','topic','rating','fields','io']},ref=q.get('ref',''),desc=q.get('desc',''),parent=q.get('parent'),count=count))
    return ids,client

def cases(q,io,seed,act,custom):
    if act=='custom':return [('自测',custom,None)]
    t=[('样例',x,y) for x,y in io]
    if act=='submit':
        t += [('固定',x,y) for x,y in q['fixed']]
        t += [('抽测',x,y) for x,y in random.Random(str(seed)+'/'+q['id']).sample(q['pool'],q['draw'])]
    return t

FILES=['自编题','选择题','选择变式','填空题','填空变式']
def catalogue(overrides=None):
    def read(name):
        if overrides and name in overrides:return overrides[name]
        return globals()['read'](name)
    ids,pr=load(read)
    topics=read('知识点.json')
    require(type(topics)==list and len(topics)==15 and all(type(t)==str and t.strip() and '<' not in t for t in topics),'知识点索引无效。')
    seen={};quiz=[]
    for name,kind,ext in [('选择题','选',False),('选择变式','选',True),('填空题','填',False),('填空变式','填',True)]:
        rows=read(name+'.json')
        require(type(rows)==list and rows,name+' 应为非空数组。')
        for q in rows:
            id=q['id']
            require(re.fullmatch('[新选填练A-Za-z0-9]{2,18}',id) and id not in seen and id not in ids,name+' ID 重复或无效：'+str(id))
            require(q.get('parent') is None and 'k' not in q and not q.get('io'),id+' 不可混入编程字段。')
            require(all(type(q.get(field,''))==str for field in ['code','desc','tag']),id+' 代码或题面必须是文本。')
            require(type(q['rating'])==list and len(q['rating'])==2 and type(q['rating'][1])==str and q['rating'][1].strip(),id+' 难度必须包含星级和说明。')
            require(q['type']==kind and q.get('variant',False) is ext and type(q['topic'])==int and 0<=q['topic']<len(topics),id+' 类型或知识点错误。')
            require(all(type(q[f])==str and q[f].strip() for f in ['title','why']) and type(q['rating'][0])==int and 1<=q['rating'][0]<=5 and type(q['rating'][1])==str,id+' 题名、解析或难度有误。')
            if kind=='选':
                require(type(q['opt'])==list and len(q['opt'])==4 and all(isinstance(t,str) and t.strip() for t in q['opt']) and len(set(t.strip() for t in q['opt']))==4 and q['key'] in list('ABCD') and type(q['sol'])==str,id+' 选项或答案有误。')
            else:
                require(q.get('code','').strip() and not q.get('opt') and type(q['key'])==list and 1<=len(q['key'])<=5 and all(type(t)==str and t for t in q['key']),id+' 填空答案无效。')
            if q.get('manual') is not None:require(type(q.get('manual'))==bool,id+' 自评标志错误。')
            require(type(q.get('alternatives',[]))==list and all(isinstance(t,list) and all(type(s)==str for s in t) for t in q.get('alternatives',[])),id+' 等价写法格式错误。')
            seen[id]=q;quiz.append(q)
    for q in quiz:
        if q.get('variant'):continue
        r=q.get('related',[])
        require(type(r)==list and len(r)==len(set(r))==3 and all(x in seen and seen[x].get('variant') and seen[x]['type']==q['type'] and seen[x]['topic']==q['topic'] for x in r),q['id']+' 关联的三道变式需同题型、同知识点且不同 ID。')
    lessons=[];message=''
    try:
        cards=read('知识讲解.json') if (ROOT/'知识讲解.json').is_file() else []
        if not cards:return ids,dict(questions=quiz+pr,topics=topics,lessons=[],lessonError='此源码副本未附知识讲解。')
        require(type(cards)==list and len(cards)==len(topics),'讲解数量应和知识点数量一致。')
        for i,c in enumerate(cards):
            require(isinstance(c,dict) and type(c.get('topic'))==int and c['topic']==i and c.get('name')==topics[i],f'请检查第 {i+1} 条的 topic 和 name。')
            require(type(c.get('definition'))==str and all(type(c.get(k))==str and c[k].strip() for k in ('principle','code','output','walkthrough','pitfall','check')),f'请检查第 {i+1} 条讲解内容。')
        lessons=cards
    except Exception as exc:
        message='知识讲解.json 读取失败，练习可继续。'+str(exc)
    return ids,dict(questions=quiz+pr,topics=topics,lessons=lessons,lessonError=message)
def merge(name,rows):
    require(name in FILES and isinstance(rows,list) and rows,'请选择有效的题库文件和非空 JSON 数组。')
    file=name+'.json'
    old=read(file)
    indexed={r['id']:r for r in old}
    add=[];change=[];seen=set()
    for r in rows:
        require(isinstance(r,dict) and type(r.get('id'))==str,'每条题目必须有字符串 ID。')
        k=r['id']
        require(k not in seen,'文件内 ID 重复：'+k)
        seen.add(k)
        if k not in indexed:add.append(k)
        elif indexed[k]!=r:change.append(k)
        indexed[k]=r
    values=list(indexed.values())
    db,display=catalogue({file:values})
    return db,display,dict(added=add,changed=change,unchanged=len(rows)-len(add)-len(change)),values
