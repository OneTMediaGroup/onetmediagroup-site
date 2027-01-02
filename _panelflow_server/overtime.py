import shifts
from datetime import date,datetime,timedelta
from decimal import Decimal
from html import escape as e
import re
def setup(c):
    c.execute('create table declined(day text,uid text,primary key(day,uid))')
    c.execute('create table verbal(id integer primary key,day text,uid text,hh text,n integer,note text,actor text,state text,baseline text,created text default current_timestamp)')
    c.execute('create table offers(day text,uid text references users(id),minutes int,primary key(day,uid))')
    c.execute('create unique index one_ot_day on overtime(day,uid)')
def minutes(value):
    if not value:return 0
    if not re.fullmatch(r'(?:[0-9]{1,2}(?:[.][0-9]{1,2})?|[.][0-9]{1,2})',value):
        raise ValueError('Enter decimal hours, for example 2.5.')
    n=Decimal(value)*60
    if n>=930 or n!=int(n):raise ValueError('Use whole minutes in decimal hours, such as 2.25 or 2.5, below 15.5 hours.')
    return int(n)
def hours(n):return f'{n/60:.2f}'.rstrip('0').rstrip('.')
def week(d):return d-timedelta(days=d.weekday())
def staff(s,c):
    return [(u['id'],u['name']) for u in c.execute('select * from users where active=1 order by name,id') if s.cfg.base(c,u)==s.OP]
def records(c,start):
    data={}
    for r in c.execute('select a.day,a.uid,a.minutes,coalesce(o.minutes,0),coalesce(o.hh,"") from offers a left join overtime o on a.uid=o.uid and a.day=o.day where a.day between ? and ?',(str(start),str(start+timedelta(days=6)))):
        data[r[1],r[0]]=tuple(r)[2:]
    for r in c.execute('select uid,day from declined where day between ? and ?',(str(start),str(start+timedelta(days=6)))):
        key=tuple(r)
        if key in data:data[key]=(*data[key][:2],'no')
    return data
def snapshot(s,data,keys):
    return s.digest(repr([(key,data.get(key)) for key in keys]))
def save(s,c,actor,role,a,val):
    if a in ('verbal','confirmot','declineot'):return register(s,c,actor,role,a,val)
    d=date.fromisoformat(val('day'));start=week(d);data=records(c,start)
    people=dict(staff(s,c))
    if a=='offerot':
        uid=val('operator')
        s.check(uid in people and (role in (s.MGR,s.SUPV) or role==s.OP and actor==uid))
        keys=[(uid,str(start+timedelta(days=j))) for j in range(7)]
    else:
        s.check(role in (s.MGR,s.SUPV) and d>=date.today())
        keys=[(u,str(d)) for u in people if any(data.get((u,str(d)),())[:2])]
        scope=val('scope')
        if scope!='all':
            s.check(scope in {str(i) for i in range(len(people))})
            target=(list(people)[int(scope)],str(d))
            s.check(target in keys)
            keys=[target]
    s.check(val('snapshot')==snapshot(s,data,keys),'The schedule changed. Refresh and review it again.')
    for j,key in enumerate(keys):
        uid,day=key
        if day<str(date.today()):continue
        offered,approved,hh=data.get(key,(0,0,''))
        if a=='offerot':
            n=minutes(val('h'+str(j)))
            s.check(n==offered or n>=approved,'Ask a supervisor to reduce approved OT first.')
            if n==offered:continue
            c.execute('delete from declined where day=? and uid=?',(day,uid))
            c.execute('insert or replace into offers values(?,?,?)',(day,uid,n))
            detail='Available'
        else:
            decision=val('decision')
            if scope=='all':
                s.check(decision in ('yes','no'))
                if approved>offered:continue
            s.check(decision in ('yes','adjust','no','pending'))
            shift=datetime.strptime(val('start'+str(j) if scope=='all' else 'regular'),'%H:%M').strftime('%H:%M')
            n=minutes(val('amount')) if decision=='adjust' else 0
            if decision=='yes':
                s.check(offered>0)
                n=offered
            elif decision=='adjust':
                s.check(0<n<=max(offered,approved),'Check approved hours for '+people[uid])
            else:n=0
            if n==approved and (shift==hh if n else (hh=='no')==(decision=='no')):continue
            c.execute('delete from declined where day=? and uid=?',(day,uid))
            c.execute('delete from overtime where day=? and uid=?',(day,uid))
            if n:c.execute('insert into overtime values(?,?,?,?)',(day,shift,uid,n))
            if decision=='no':c.execute('insert into declined values(?,?)',(day,uid))
            detail='Approved for '+shift if n else 'Not required' if decision=='no' else 'Pending'
        s.audit(c,actor,f"OT · {people[uid]} · {day} · {detail} · {hours(n)} h")
def status(n,a,hh):
    if a:return '<strong class="otyes">Approved</strong>'
    if not n:return '—'
    return '<strong class="otno">Not required</strong>' if hh=='no' else '<strong class="otwait">Pending</strong>'

def screen(s,c,uid,role,q,form):
    today=date.today();d=date.fromisoformat(q.get('ot',[str(today)])[0]);start=week(d)
    days=[start+timedelta(days=j) for j in range(7)]
    data=records(c,start);manage=role in (s.MGR,s.SUPV)
    view='labour' if manage else 'mine'
    people=staff(s,c) if manage else [(uid,s.get(c,'users',uid)['name'])]
    def link(day,label):return f'<a href="/?view={view}&amp;ot={day}">{label}</a>'
    def hidden(keys):return s.field('day','','hidden',d)+s.field('snapshot','','hidden',snapshot(s,data,keys))
    def box(j,n,label,maximum=927):
        return f'<input aria-label="{e(label)}" type=number min=0 max="{hours(maximum)}" step="0.05" name=h{j} value="{hours(n)}" required>'
    out=f'<a href="/?view={view}">← Back</a><h2>Overtime · {start:%b %d} – {days[-1]:%b %d, %Y}</h2><section>'+link(d-timedelta(days=7),'← Previous week')+link(today,'Today')+link(d+timedelta(days=7),'Next week →')+'</section>'
    out+='<p>Enter decimal hours. 2.5 means 2 hours 30 minutes. Only approved hours extend the shift.</p>'
    if q.get('saved'):out+='<p class="setup">Overtime schedule saved.</p>'
    if 'editot' not in q:out+=requests(s,c,uid,manage,people,form,start)
    if not manage or 'editot' in q:
        target=q.get('editot',[uid])[0] if manage else uid
        s.check(target in dict(people))
        keys=[(target,str(day)) for day in days];rows=[]
        for j,key in enumerate(keys):
            n,a,hh=data.get(key,(0,0,''))
            rows.append((days[j].strftime('%a %b %d'),box(j,n,key[1]) if days[j]>=today else hours(n),hours(a)+' h' if a or hh=='no' else '—',status(n,a,hh),finish(c,key[1],hh,a) if a else '—'))
        body=hidden(keys)+s.field('operator','','hidden',target)+s.table('Day|Available hours|Approved|Decision|Shift ends',rows)
        return out+'<h3>'+e(dict(people)[target])+'</h3>'+form('offerot','Save availability',body)
    out+='<p>Hours available / approved. Select a cell to decide, a day for totals and bulk actions, or a name to edit availability.</p>'
    rows=[];dialogs=[];totals=[[0,0] for day in days]
    def popup(title,label,body):
        k='ot'+str(len(dialogs))
        dialogs.append(f'<dialog class="otbox" id="{k}" aria-labelledby="{k}title"><button type="button" data-close>Close</button><h3 id="{k}title">{title}</h3>{body}</dialog>')
        return f'<button type="button" class="otpick" data-popup="{k}" aria-haspopup="dialog" aria-label="{title}">{label}</button>'
    def fields(day,keys,scope):
        return ''.join(f'<input type="hidden" name="{k}" value="{v}">' for k,v in [('day',day),('snapshot',snapshot(s,data,keys)),('scope',scope)])
    for idx,(u,name) in enumerate(people):
        cells=[f'<a href="/?view=labour&amp;ot={d}&amp;editot={s.urlencode({"u":u})[2:]}">{e(name)}</a>']
        for j,day in enumerate(days):
            key=(u,str(day))
            n,a,hh=data.get(key,(0,0,''))
            totals[j][0]+=n;totals[j][1]+=a
            cell='—' if not (n or a) else hours(n)+' / <b>'+hours(a)+'</b><br>'+status(n,a,hh)
            if day>=today and (n or a):
                body=fields(day,[key],idx)+s.field('regular','Regular shift start','time',hh if a else shifts.start(c,u,day))
                opts=[('','Choose a decision')]
                if n:opts.append(('yes','Approve '+hours(n)+' h'))
                opts.extend([('adjust','Adjust hours'),('no','Not required'),('pending','Return to pending')])
                body+=s.select('decision',opts,'Decision')+f'<label hidden>Hours<input name="amount" type="number" min="0.05" max="{hours(max(n,a))}" step="0.05" value="{hours(a or n)}" disabled required></label>'
                info=f'<p>Available {hours(n)} h · Approved {hours(a)} h · {status(n,a,hh)}</p>'
                cell=popup(f'{e(name)} · {day:%A, %b %d}',cell,info+form('approveot','Save decision',body))
            cells.append(cell)
        rows.append(cells)
    rows.append(['<b>Total hours</b>']+[hours(n)+' / <b>'+hours(a)+'</b>' for n,a in totals])
    grid=s.table('Operator|'+'|'.join(day.strftime('%a %d') for day in days),rows)
    for j,day in enumerate(days):
        title=day.strftime('%a %d')
        n,a=totals[j]
        keys=[(u,str(day)) for u,name in people if any(data.get((u,str(day)),())[:2])]
        eligible=[key for key in keys if data[key][0]>=data[key][1]]
        info=f'<p>{hours(n)} h available · {hours(a)} h approved</p>'
        for shift in sorted({data[key][2] for key in keys if data[key][1]}):
            info+=f'<a class="joblink" href="/?view=labour&amp;day={day}&amp;shift={shift}">Labour report · {shift} shift</a>'
        if day>=today and eligible:
            body=fields(day,keys,'all')+s.select('decision',[('','Choose a decision'),('yes','Approve all'),('no','Not required for all')],'Decision')
            body+='<details><summary>Check regular shift starts</summary>'
            for i,key in enumerate(keys):
                if key in eligible:
                    body+=s.field('start'+str(i),dict(people)[key[0]],'time',data[key][2] if data[key][1] else shifts.start(c,key[0],day))
            info+=f'<p>Replaces decisions for {len(eligible)} available operators on this day. Verbal OT above availability is excluded.</p>'+form('approveot','Save for this day',body+'</details>')
        head=popup(day.strftime('%A, %b %d'),title,info)
        grid=grid.replace('<th>'+title+'</th>',('<th class="selectedday">' if day==d else '<th>')+head+'</th>')
    return out+f'<div class="otweek">{grid}</div>'+''.join(dialogs)
def finish(c,day,hh,n):
    t=datetime.fromisoformat(day+' '+hh)+timedelta(seconds=shifts.duration(c,day,hh)+60*n)
    return t.strftime('%H:%M')+(' (+1 day)' if str(t.date())!=day else '')

def register(s,c,actor,role,a,val):
    manage=role in (s.SUPV,s.MGR)
    day=val('day')
    people=dict(staff(s,c))
    if a=='verbal':
        uid=val('operator')
        s.check(uid in people and (manage or role==s.OP and uid==actor))
        s.check(day in [str(date.today()-timedelta(days=i)) for i in (0,1)],'Choose today or yesterday.')
        n=minutes(val('total'))
        hh=datetime.strptime(val('regular'),'%H:%M').strftime('%H:%M')
        note=val('reason').strip()
        s.check(n>0 and 0<len(note)<=200,'Enter positive hours and a short reason.')
        s.check(not c.execute("select 1 from verbal where day=? and uid=? and state='Pending'",(day,uid)).fetchone(),'Review the pending request first.')
        old=current(c,day,uid)
        s.check(old=='None' or n>old[0],'Enter the full total, including previously approved OT.')
        state='Confirmed' if manage else 'Pending'
        c.execute('insert into verbal(day,uid,hh,n,note,actor,state,baseline) values(?,?,?,?,?,?,?,?)',(day,uid,hh,n,note,actor,state,str(old)))
    else:
        s.check(manage)
        r=c.execute("select * from verbal where id=? and day=? and state='Pending'",(val('request'),day)).fetchone()
        s.check(r is not None,'Already reviewed.')
        uid,hh,n,note=r['uid'],r['hh'],r['n'],r['note']
        state='Confirmed' if a=='confirmot' else 'Declined'
        if state=='Confirmed':
            s.check(uid in people and str(current(c,day,uid))==r['baseline'],'Approval changed. Review before declining this request.')
        c.execute('update verbal set state=? where id=?',(state,r['id']))
    if state=='Confirmed':
        c.execute('delete from declined where day=? and uid=?',(day,uid))
        c.execute('insert or ignore into offers values(?,?,0)',(day,uid))
        c.execute('insert or replace into overtime values(?,?,?,?)',(day,hh,uid,n))
    s.audit(c,actor,f'Verbal OT · {people.get(uid,"Inactive operator")} · {day} {hh} · {hours(n)} h · {state} · {note}')

def current(c,day,uid):
    r=c.execute('select minutes,hh from overtime where day=? and uid=?',(day,uid)).fetchone()
    return tuple(r) if r else 'None'

def requests(s,c,uid,manage,people,form,start):
    today=date.today()
    body=s.select('operator',[('','Choose operator')]+people,'Operator') if manage else s.field('operator','','hidden',uid)
    body+=s.select('day',[(str(today-timedelta(days=i)),label+' · '+str(today-timedelta(days=i))) for i,label in enumerate(['Today','Yesterday'])],'Shift began')
    body+=s.field('regular','Regular shift start','time','08:00')+s.field('total','Total OT hours')+s.field('reason','Who asked or why')
    out='<details><summary>Register verbal OT</summary><p>Include any OT already approved. Enter the full total for the shift. This leaves recorded time unchanged.</p>'+form('verbal','Register and confirm' if manage else 'Send to supervisor',body)+'</details>'
    rows=[]
    for r in c.execute("""select v.*,u.name from verbal v join users u on u.id=v.uid
        where (? or v.uid=?) and (state='Pending' or day between ? and ?) order by id desc""",(manage,uid,str(start),str(start+timedelta(days=6)))):
        action=r['state']
        if manage and action=='Pending':
            hidden=s.field('day','','hidden',r['day'])+s.field('request','','hidden',r['id'])
            action=form('confirmot','Confirm',hidden)+form('declineot','Decline',hidden)
        rows.append((e(r['name']),r['day']+' '+r['hh'],hours(r['n'])+' h',e(r['note']),action))
    return out+('<h3>Verbal overtime</h3>'+s.table('Operator|Shift start|Total OT|Reason|Status',rows) if rows else '')
