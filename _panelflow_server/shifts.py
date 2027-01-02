from datetime import date,datetime,timedelta
from html import escape as e
import re

def setup(c):
    c.execute('create table shift_patterns(day text,name text,begin text,finish text,active int,primary key(day,name))')
    c.executemany("insert into shift_patterns values('0001-01-01',?,?,?,1)",[('Day','08:00','16:30'),('Afternoon','16:00','00:30'),('Night','00:00','08:30')])
    for t in ('defaults138','cover138'):
        c.execute(f'create table {t}(uid text,day text,shift text,primary key(uid,day))')
def shift_patterns(c,d):
    result={}
    for r in c.execute('select * from shift_patterns where day<=? order by day,rowid',(str(d),)):
        if r['active']:result[r['name']]=(r['begin'],r['finish'])
        else:result.pop(r['name'],None)
    return result
def times(c,d):return {k:v[0] for k,v in shift_patterns(c,d).items()}
def length(a,b):
    def minutes(t):return int(t[:2])*60+int(t[3:])
    return (minutes(b)-minutes(a))%1440
def duration(c,d,hh):
    return next((length(a,b)*60 for a,b in shift_patterns(c,d).values() if a==hh),30600)
def default(c,u,d):
    r=c.execute('select shift from defaults138 where uid=? and day<=? order by day desc limit 1',(u,str(d))).fetchone()
    opts=times(c,d)
    return r[0] if r and r[0] in opts else next(iter(opts))
def assigned(c,u,d):
    r=c.execute('select shift from cover138 where uid=? and day=?',(u,str(d))).fetchone()
    return r[0] if r else default(c,u,d)
def start(c,u,d):return times(c,d)[assigned(c,u,d)]
def sync(c,u,d):
    c.execute('update overtime set hh=? where uid=? and day=?',(start(c,u,d),u,str(d)))
def save(s,c,actor,role,a,val):
    today=str(date.today())
    opts=shift_patterns(c,today)
    if a in ('pattern139','retire139'):
        s.check(role==s.MGR)
        name=val('label')
        s.check(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _-]{0,29}',name) and name.lower() not in ('all shifts','use default'),'Choose a short shift name.')
        if a=='retire139':
            s.check(name in opts and len(opts)>1,'Keep at least one shift.')
            for r in c.execute('select * from users where active'):
                if s.cfg.base(c,r)==s.OP:s.check(default(c,r['id'],today)!=name,'Move regular operators before removing this shift.')
            s.check(not c.execute('select 1 from cover138 where day>=? and shift=?',(today,name)).fetchone(),'Move future cover first.')
            begin,end=opts[name]
            c.execute('insert or replace into shift_patterns values(?,?,?,?,0)',(today,name,begin,end))
            return s.audit(c,actor,'Retired shift · '+name)
        begin,end=[datetime.strptime(val(k),'%H:%M').strftime('%H:%M') for k in ('begin','finish')]
        if val('mode')=='new':
            s.check(not c.execute('select 1 from shift_patterns where lower(name)=lower(?)',(name,)).fetchone(),'Choose an unused shift name.')
        else:s.check(name in opts)
        s.check(length(begin,end)>30 and all(k==name or v[0]!=begin for k,v in opts.items()),'Use a distinct start and allow more than 30 minutes.')
        old=opts.get(name)
        c.execute('insert or replace into shift_patterns values(?,?,?,?,1)',(today,name,begin,end))
        if old:
            c.execute('update overtime set hh=? where hh=? and day>=?',(begin,old[0],today))
        return s.audit(c,actor,f'Shift · {name} · {begin} – {end}')
    s.check(role in (s.SUPV,s.MGR))
    u=val('operator');r=s.get(c,'users',u)
    s.check(r['active'] and s.cfg.base(c,r)==s.OP)
    if a=='regular139':
        v=val('regular')
        s.check(v in opts)
        c.execute('insert or replace into defaults138 values(?,?,?)',(u,today,v))
        for row in c.execute('select day from overtime where uid=? and day>=?',(u,today)).fetchall():sync(c,u,row[0])
        return s.audit(c,actor,f"Regular shift · {r['name']} · {v}")
    d=date.fromisoformat(val('day'));v=val('temporary')
    s.check(d>=date.today() and v in (*opts,'Use default'))
    end=date.fromisoformat(val('until',False) or str(d))
    s.check(end>=d,'Through must be on or after From.')
    c.execute('delete from cover138 where uid=? and day between ? and ?',(u,str(d),str(end)))
    if v in opts:
        c.executemany('insert into cover138 values(?,?,?)',((u,str(d+timedelta(days=i)),v) for i in range((end-d).days+1)))
    for row in c.execute('select day from overtime where uid=? and day between ? and ?',(u,str(d),str(end))).fetchall():
        sync(c,u,row[0])
    s.audit(c,actor,f"Shift cover · {r['name']} · {d} through {end} · {v}")

def ranges(c,u,today):
    spans=[]
    for row in c.execute('select day,shift from cover138 where uid=? and day>=? order by day',(u,str(today))):
        day=date.fromisoformat(row['day'])
        if spans and spans[-1][2]==row['shift'] and (day-spans[-1][1]).days==1:
            spans[-1][1]=day
        else:spans.append([day,day,row['shift']])
    return '<br>'.join(e(f'{v} · {a}' + (f' to {b}' if a!=b else '')) for a,b,v in spans)

def screen(s,c,role,form):
    today=date.today();opts=shift_patterns(c,today)
    def hidden(k,v):return f'<input type=hidden name="{k}" value="{e(v)}">'
    def editor(name='',a='',b=''):
        body=hidden('mode','edit' if name else 'new')+(hidden('label',name) if name else s.field('label','Shift name'))
        return form('pattern139','Save shift',body+s.field('begin','Start','time',a)+s.field('finish','End','time',b))
    rows=[]
    for k,(a,b) in opts.items():
        actions=s.fold('Edit',editor(k,a,b)+s.fold('Remove shift',form('retire139','Confirm removal',hidden('label',k)))) if role==s.MGR else ''
        rows.append((e(k),a,b+(' (+1 day)' if b<a else ''),actions))
    out=s.table('Shift|Start|End|',rows)
    if role==s.MGR:out+=s.fold('Add shift',editor())
    out+='<h2>Operators</h2><p>Regular changes apply from today. Temporary cover replaces any cover on the selected dates, including weekends. Approved OT follows the shift. The regular shift resumes automatically unless another cover is scheduled.</p>'
    rows=[]
    for r in c.execute('select * from users where active order by dept,name'):
        if s.cfg.base(c,r)!=s.OP:continue
        u=r['id'];reg=default(c,u,today);who=hidden('operator',u)
        regular=form('regular139','Save regular shift',who+s.choices('regular',[reg]+[k for k in opts if k!=reg],'Regular shift'))
        cover=form('shiftcover','Save cover',who+s.field('day','From','date',today,f'required min="{today}"')+s.field('until','Through (leave blank for one day)','date','',f'min="{today}"')+s.select('temporary',[('','Choose shift')]+[(k,k) for k in opts]+[('Use default','Remove cover')],'Temporary shift'))
        dates=ranges(c,u,today)
        rows.append((e(r['name']),e(r['dept']),e(reg),dates or '—',s.fold('Change regular',regular)+s.fold('Temporary cover',cover)))
    return out+s.table('Operator|Department|Regular shift|Temporary cover|Actions',rows)
