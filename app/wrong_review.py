"""Build a minimal post-attempt review from durable local history only."""
import json


def clip(x,n):
    x=x if isinstance(x,str) else json.dumps(x,ensure_ascii=False)
    return x.replace('\0','')[:n]


def from_record(catalog,state,id,at):
    q=next((q for q in catalog['questions'] if q['id']==id),None)
    row=next((r for r in reversed(state.get('history',[])) if r.get('id')==id and r.get('at')==at and r.get('ok') is False),None)
    if not q or not row:
        raise ValueError('仅能复盘已落盘的错题。')
    topic=q.get('topic')
    lesson=next((l for l in catalog.get('lessons',[]) if l.get('topic')==topic),{})
    evidence=clip(row.get('value') or '未通过',400)
    context=dict(title=clip(q['title'],180),lang=clip(row.get('lang') or {'编':'C','选':'选择题','填':'填空题'}[q['type']],30),
                 topic=clip(lesson.get('name',''),150),verdict=clip(evidence,120),
                 statement=clip(q.get('desc',q.get('code','')),1200))
    if q['type']!='编':
        context['expected']=clip(q.get('key',''),300)
    elif row.get('serial') is not None:
        z=next((z for z in state.get('oj',{}).get('logs',[]) if z.get('id')==id and z.get('serial')==row['serial'] and z.get('status') not in ('AC','匹配')),None)
        if z:
            context['code']=clip(z.get('code') or '',4000)
            context['feedback']=clip(z.get('build',{}).get('err') or '',500)
            failed=next((p for p in z.get('rows',[]) if p.get('status') not in ('AC','匹配')),None)
            if failed:
                context.update(input=clip(failed.get('input',''),180),actual=clip(failed.get('out',''),180),expected=clip(failed.get('want',''),180))
    if row.get('mode')=='限时':
        step='这次是作答超时，不是程序运行超时。复盘时先列出输入、输出和两个边界用例，再给读题、写代码和自测分别留时间。'
    elif evidence.startswith('CE'):
        step='先重现第一个编译错误，确认括号、分号、声明和变量作用域。修完第一处再重新运行，避免被连锁报错误导。'
    elif evidence.startswith('WA'):
        step='先手算首个未通过的案例，再逐步对照输入读取、循环边界和输出格式。只改一个假设，然后重跑。'
    else:
        step='先写下你当时的判断依据，再对照这一题考查的概念，试着不看答案复做一道同类题。'
    lesson_text='\n'.join(clip(lesson.get(k,''),450) for k in ('definition','pitfall') if lesson.get(k))
    return context, '\n\n'.join(x for x in (step,lesson_text) if x)
