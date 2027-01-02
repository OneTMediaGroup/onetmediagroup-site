from datetime import date,timedelta
from html import escape as e
import json
DAYS=['Monday','Tuesday','Wednesday','Thursday','Friday']
def setup(c):
    c.execute('create table duties(id integer primary key,label text unique collate nocase,active integer default 1,version integer default 1)')
    c.execute('create table patterns(team integer, effective text, qualified text, plan text, rotate integer, primary key(team,effective))')
    c.execute('create table covers(team integer,day text,first text,second text,reason text,primary key(team,day))')
def pattern(c,i,d):
    return c.execute('select * from patterns where team=? and effective<=? order by effective desc limit 1',(i,str(d))).fetchone()
def cover(c,i,d):
    return c.execute('select * from covers where team=? and day=?',(i,str(d))).fetchone()
def primary(c,i,d):
    r=cover(c,i,d)
    if r:return r['first']
    p=pattern(c,i,d)
    if not p or d.weekday()>4:return ''
    ids=json.loads(p['plan'])
    offset=(d-date.fromisoformat(p['effective'])).days//7 if p['rotate'] else 0
    return ids[(d.weekday()+offset)%5]
def pair(c,i,d):
    a=primary(c,i,d)
    r=cover(c,i,d)
    if r:return a,r['second']
    if not a:return '',''
    b=primary(c,i,d-timedelta(days=3 if d.weekday()==0 else 1))
    return a,b if b!=a else ''
def seed(c):
    monday=date.today()-timedelta(days=date.today().weekday()+14)
    for n,label in enumerate(['Device inspection','GPP panel inspection','Panel inspection','Aurora technicians']):
        i=c.execute('insert into duties(label) values(?)',(label,)).lastrowid
        ids=['1001','1002','1003']
        plan=[ids[(j+n)%3] for j in [0,1,2,0,1]]
        c.execute('insert into patterns values(?,?,?,?,?)',(i,str(monday),json.dumps(ids),json.dumps(plan),int(n==3)))
def pool(s,c):
    return {u['id']:u['name'] for u in c.execute('select * from users where active=1 order by name') if s.cfg.base(c,u)==s.OP}
def change(s,c,u,a,val,num,existing,f):
    s.check(s.cfg.base(c,u) in (s.MGR,s.SUPV))
    people=pool(s,c)
    if a=='newduty':
        label=val('label')
        s.check(len(label)<=60,'Use a shorter name')
        c.execute('insert into duties(label) values(?)',(label,))
        return s.audit(c,u['id'],'Inspection group added · '+label)
    g=existing('duties');i=g['id']
    detail=''
    if a=='retireduty':
        s.bump(c,'duties',g,active=1-g['active'])
        detail='Retired' if g['active'] else 'Restored'
    else:
        s.check(g['active'])
        d=date.fromisoformat(val('day'))
        s.check(d>=date.today(),'Choose today or a future date.')
        if a=='pattern':
            ids=f.get('qualified',[])
            plan=[val('p'+str(j)) for j in range(5)]
            s.check(len(set(ids))>=2 and set(ids)<=set(people) and set(plan)<=set(ids),'Choose at least two eligible operators and select only eligible names for the weekdays.')
            future=s.one(c,'select effective from patterns where team=? and effective>? order by effective limit 1',i,str(d))
            for r in c.execute('select * from covers where team=? and day>=? and day<?',(i,str(d),future['effective'] if future else '9999-12-31')):
                s.check({r['first'],r['second']}<=set(ids),'Remove conflicting date overrides first.')
            c.execute('insert or replace into patterns values(?,?,?,?,?)',(i,str(d),json.dumps(ids),json.dumps(plan),int('rotate' in f)))
            detail='Schedule effective '+str(d)+' · '+', '.join(people[x] for x in plan)+' · Eligible: '+', '.join(people[x] for x in ids)+(' · rotating' if 'rotate' in f else ' · fixed')
        elif a=='cover':
            p=pattern(c,i,d);first=val('first');second=val('second');reason=val('reason')
            s.check(p and first!=second and {first,second}<=set(json.loads(p['qualified']))&set(people),'Select two distinct active, eligible operators.')
            c.execute('insert or replace into covers values(?,?,?,?,?)',(i,str(d),first,second,reason))
            detail=f'{d} · {people[first]} / {people[second]} · {reason}'
        else:
            s.check(cover(c,i,d),'Override already removed')
            c.execute('delete from covers where team=? and day=?',(i,str(d)))
            detail='Removed override '+str(d)
        c.execute('update duties set version=version+1 where id=?',(i,))
    s.audit(c,u['id'],g['label']+' · '+detail)
def screen(s,c,q,form,uid,role,brief=False):
    edit=role in (s.SUPV,s.MGR)
    people=pool(s,c)
    today=date.today()
    selected=today if brief else date.fromisoformat(q.get('week',[str(today)])[0])
    start=selected-timedelta(days=selected.weekday())
    groups=list(c.execute('select * from duties order by id'))
    if brief:
        jobs=[]
        for g in groups:
            if not g['active']:continue
            i=g['id'];p=pattern(c,i,today)
            if p and uid in json.loads(p['qualified']):
                for duty,who in zip(('Primary','Backup'),pair(c,i,today)):
                    if who==uid:jobs.append(e(g['label'])+' · '+duty)
        return '<div class="setup"><b>Today’s inspection duties</b> &nbsp; '+' &nbsp; | &nbsp; '.join(jobs)+' · <a href="/?view=inspections">View schedule</a></div>' if jobs else ''
    def link(n,title):return f'<a href="/?view=inspections&week={start+timedelta(days=n)}">{title}</a>'
    out='<section class="filters112">'+link(-7,'← Previous')+'<b>'+start.strftime('%b %d')+' – '+(start+timedelta(days=6)).strftime('%b %d, %Y')+'</b>'+link(7,'Next →')+'<a href="/?view=inspections">This week</a></section>'
    out+='<p>Backup defaults to the previous weekday’s primary. Check coverage when the same person repeats or a weekday is a holiday. Open a group for details.</p>'
    if edit:out+=s.fold('Add inspection group',form('newduty','Add group',s.field('label','Group name')))
    def pick(k,label,ids,default):
        return '<label>'+label+'<select required name="'+k+'"><option value="">Choose operator</option>'+''.join('<option value="'+e(j)+'" '+('selected' if j==default else '')+'>'+e(people[j])+'</option>' for j in people if j in ids)+'</select></label>'
    def hidden(day):return s.field('day','','hidden',day)
    for g in groups:
        i=g['id'];label=e(g['label'])
        if not g['active']:
            if edit:out+=s.fold(label+' · Retired',form('retireduty','Restore group','',g))
            continue
        rows=[];missing=0;mine=0;summary=''
        for j in range(7):
            d=start+timedelta(days=j);p=pattern(c,i,d);r=cover(c,i,d)
            if j>4 and not r and not edit:continue
            a,b=pair(c,i,d)
            allowed=set(json.loads(p['qualified']))&set(people) if p else set()
            if (j<5 or r) and not {a,b}<=allowed:missing+=1
            if uid in (a,b) and uid in allowed:mine+=1
            if d==today and (j<5 or r):
                names=[e(people[k]) if k in allowed else 'Needs cover' for k in (a,b)]
                summary=' · Today: '+names[0]+' · Backup: '+names[1]
            def who(k):
                if j>4 and not r:return '—'
                return ('<b>'+e(people[k])+'</b>' if k in allowed else '<strong class="missing">Needs cover</strong>')
            tools='Override' if r else ''
            if edit and d>=today and p:
                body=hidden(d)+pick('first','Primary',allowed,a)+pick('second','Backup',allowed,b)+s.field('reason','Reason')
                tools=s.fold('Change' if r else 'Set cover',form('cover','Save for '+d.strftime('%b %d'),body,g)+(form('clearcover','Remove override',hidden(d),g) if r else ''))
            rows.append((d.strftime('%a · %b %d')+(' · Today' if d==today else ''),who(a),who(b),tools))
        text=s.table('Day|Primary|Backup|Coverage',rows)
        if edit:
            anchor=max(start,today)
            p=pattern(c,i,anchor)
            ids=json.loads(p['qualified']) if p else []
            plan=json.loads(p['plan']) if p else ['']*5
            body=s.field('day','Effective from','date',anchor,'min="'+str(today)+'" required')
            body+='<fieldset><legend>Eligible operators</legend>'+''.join('<label><input type=checkbox name=qualified value="'+e(k)+'" '+('checked' if k in ids else '')+'>'+e(n)+'</label>' for k,n in people.items())+'</fieldset>'
            body+=''.join(pick('p'+str(j),day,people,plan[j]) for j,day in enumerate(DAYS))
            body+=s.box('rotate','Advance one weekday slot every 7 days from effective date',p and p['rotate'])
            text+=s.fold('Eligibility & weekly pattern','<p>Set the first five weekday slots. Date overrides take priority. Only include operators qualified by the plant.</p>'+form('pattern','Save schedule',body,g))
            text+=s.fold('Manage group',form('retireduty','Retire group','',g))
        out+=s.fold(label+summary+' · '+(str(missing)+(' day needs cover' if missing==1 else ' days need cover') if missing else 'Covered')+(f' · {mine} assigned to you' if mine else ''),text)
    return out
