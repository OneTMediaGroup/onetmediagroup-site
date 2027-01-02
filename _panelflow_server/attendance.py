from datetime import date,datetime,timedelta
import shifts
import re
from decimal import Decimal
hourly='Vacation (hours)'
positions=('Start of shift','End of shift','Specific time')
def units(n):
    days,rest=divmod(abs(n),480)
    hours,mins=divmod(rest,60)
    return ('−' if n<0 else '')+(' '.join(x for x in [f'{days}d' if days else '',f'{hours}h' if hours else '',f'{mins}m' if mins else ''] if x) or '0h')
def window(r,day,hh,regular):
    if not r or r['status']!=hourly:return None
    length=r['vacmins']*60
    start=stamp(day,hh,hh)+900
    if r['position']==positions[1]:start=regular-length
    if r['position']==positions[2]:start=stamp(day,hh,r['vstart'])
    return start,start+length
def gaps(a,b,left,right,vac):
    a=max(a,left);b=min(b,right)
    if a>=b:return
    if not vac or vac[1]<=a or vac[0]>=b:
        yield a,b
    else:
        if a<vac[0]:yield a,vac[0]
        if vac[1]<b:yield vac[1],b

from html import escape as e
away=('Vacation','Sick','Absent','Approved leave')
states=('Unmarked','Present','Late arrival','Early departure','Late and early',hourly)+away
def setup(c):
    c.execute('create table allowances(uid text,year int,days int,primary key(uid,year))')
    c.execute('create table attendance(day text,uid text,status text,arrival text,departure text,vacmins int default 0,position text,vstart text,primary key(day,uid))')
    c.execute('create table ge_staff(uid text primary key)')
def ge(c,u):return bool(c.execute('select 1 from ge_staff where uid=?',(u,)).fetchone())
def setge(c,u,yes):
    c.execute('delete from ge_staff where uid=?',(u,))
    if yes:c.execute('insert into ge_staff values(?)',(u,))
def plan(c,u,d):
    r=c.execute('select hh,minutes from overtime where day=? and uid=?',(d,u)).fetchone()
    hh=r[0] if r else shifts.start(c,u,d)
    base=int(datetime.fromisoformat(d+' '+hh).timestamp())
    return hh,base,base+shifts.duration(c,d,hh)+(r[1]*60 if r else 0)
def stamp(d,hh,t):
    day=date.fromisoformat(d)+timedelta(days=int(t<hh))
    return int(datetime.fromisoformat(str(day)+' '+t).timestamp())
def bounds(r,day,hh,begin,end):
    if not r:return begin,end
    if r['status'] in away:return begin,begin
    return (max(begin,stamp(day,hh,r['arrival'])) if r['arrival'] else begin,
            min(end,stamp(day,hh,r['departure'])) if r['departure'] else end)
time_rules={'arrival':('Late arrival','Late and early'),'departure':('Early departure','Late and early')}
def save(s,c,actor,role,val):
    s.check(role in (s.MGR,s.SUPV))
    u=val('operator');user=s.get(c,'users',u)
    s.check(user['active'] and s.cfg.base(c,user)==s.OP)
    d=date.fromisoformat(val('day')).isoformat()
    status=val('status')
    s.check(status in states and (status not in ('Vacation',hourly) or ge(c,u)),'Check vacation eligibility.')
    times=[]
    for k,needed in time_rules.items():
        times.append(datetime.strptime(val(k),'%H:%M').strftime('%H:%M') if status in needed else '')
    hh,a,b=plan(c,u,d)
    left=stamp(d,hh,times[0]) if times[0] else a
    right=stamp(d,hh,times[1]) if times[1] else b
    s.check(a<=left<right<=b,'Check arrival and departure against the shift hours.')
    n=0;pos=at=''
    if status==hourly:
        raw=val('vhours')
        s.check(re.fullmatch(r'[0-9]?(?:[.][0-9]{1,2})?|[0-9]',raw) and raw,'Enter vacation hours, for example 2.5.')
        mins=Decimal(raw)*60
        s.check(0<mins<480 and mins==int(mins),'Use less than 8 hours in whole minutes or choose Vacation for a full day.')
        n=int(mins);pos=val('position')
        s.check(pos in positions)
        if pos==positions[2]:at=datetime.strptime(val('vstart'),'%H:%M').strftime('%H:%M')
        regular=a+shifts.duration(c,d,hh)-s.MARGIN
        lo,hi=window(dict(status=status,vacmins=n,position=pos,vstart=at),d,hh,regular)
        s.check(a+s.MARGIN<=lo<hi<=regular,'Choose time within the regular tracking window.')
    c.execute('delete from attendance where uid=? and day=?',(u,d))
    if status!='Unmarked':c.execute('insert into attendance values(?,?,?,?,?,?,?,?)',(d,u,status,*times,n,pos,at))
    s.audit(c,actor,f"Attendance · {user['name']} · {d} · {status} "+' '.join(times)+(' · '+units(n)+' '+pos+' '+at if n else ''))
def cell(s,c,r,d,sel,form,popup):
        u=r['id'];shift=shifts.assigned(c,u,d)
        hh,a,b=plan(c,u,d)
        row=c.execute('select * from attendance where uid=? and day=?',(u,d)).fetchone()
        status=row['status'] if row else 'Unmarked'
        choices=[k for k in states if k not in ('Vacation',hourly) or ge(c,u)]
        fields=s.field('operator','','hidden',u)+s.field('day','','hidden',d)+s.field('team','','hidden',sel,'')
        fields+=s.choices('status',[status]+[k for k in choices if k!=status],'Attendance')
        for k,needed in time_rules.items():
            show=status in needed
            label='Time in' if k=='arrival' else 'Time out'
            value=e(row[k]) if row and show else ''
            rule=e('|'.join(needed))
            fields+=f'<label data-att-time="{rule}"{"" if show else " hidden"}>{label}<input name="{k}" type="time" value="{value}" {"required" if show else "disabled"}></label>'
        text=e(status)+' '+(' – '.join(filter(None,[row['arrival'],row['departure']])) if row else '')
        if ge(c,u):
            on=status==hourly
            value=str(Decimal(row['vacmins'])/60) if on else ''
            pos=row['position'] if on else positions[0]
            at=row['vstart'] if on else ''
            fields+=f'<section data-vac {" " if on else "hidden"}><label>Vacation hours<input name="vhours" type="number" min="0.05" max="7.95" step="0.05" placeholder="2.5" value="{value}"></label>'
            fields+=s.choices('position',[pos]+[x for x in positions if x!=pos],'When')+s.field('vstart','Vacation starts','time',at,'')+'</section>'
        if row:
            left,right=bounds(row,d,hh,a,b)
            vac=window(row,d,hh,a+shifts.duration(c,d,hh)-s.MARGIN)
            if vac:
                text='Vacation · '+units(row['vacmins'])+'<br>'+ ' – '.join(datetime.fromtimestamp(x).strftime('%H:%M') for x in vac)
            if c.execute("select 1 from labour where uid=? and began<? and coalesce(ended,cast(strftime('%s','now') as integer))>? and (began<? or coalesce(ended,cast(strftime('%s','now') as integer))>? or (began<? and coalesce(ended,cast(strftime('%s','now') as integer))>?))",(u,b,a,left,right,vac[1] if vac else a,vac[0] if vac else b)).fetchone():
                text+='<br><strong class="missing">Check recorded time</strong>'
        title=e(r['name'])+' · '+d
        info=e(shift)+' · '+hh+' – '+datetime.fromtimestamp(b).strftime('%H:%M')
        tone='away' if status in away else 'present' if status=='Present' else 'unset' if not row else 'partial'
        return status,popup(title,f'<span class="at-{tone}">{text if row else "—"}</span>',f'<p>{info}</p>'+form('attendance','Save',fields))

def operators(s,c):
    return [r for r in c.execute('select * from users where active order by dept,name') if s.cfg.base(c,r)==s.OP]

def batch(s,c,actor,role,action,val):
    s.check(role in (s.MGR,s.SUPV))
    day=date.fromisoformat(val('day'));d=str(day)
    people=operators(s,c)
    if action=='vac143':
        u=val('operator')
        s.check(role==s.SUPV and ge(c,u) and u in [x['id'] for x in people])
        year=int(val('year'));n=int(val('days'))
        s.check(1<=year<=9999 and 0<=n<=366)
        c.execute('insert or replace into allowances values(?,?,?)',(u,year,n))
        return s.audit(c,actor,f"Vacation allowance · {s.get(c,'users',u)['name']} · {year} · {n} days")
    team=val('team',False)
    s.check(day<=date.today() and (not team or team in shifts.times(c,d)))
    for r in people:
        u=r['id']
        if team and shifts.assigned(c,u,d)!=team:continue
        if c.execute("insert or ignore into attendance(day,uid,status,arrival,departure) values(?,?,'Present','','')",(d,u)).rowcount:
            s.audit(c,actor,f"Attendance · {r['name']} · {d} · Present")

def screen(s,c,q,form,role):
    from collections import Counter
    focus=date.fromisoformat(q.get('day',[str(date.today())])[0])
    first=focus-timedelta(days=focus.weekday())
    days=[first+timedelta(days=i) for i in range(7)]
    sel=q.get('team',[''])[0]
    teams=sorted({k for d in days for k in shifts.times(c,d)})
    if sel not in teams:sel=''
    picker='<label>Shift<select name=team><option value="">All shifts</option>'+''.join(f'<option {"selected" if k==sel else ""}>{e(k)}</option>' for k in teams)+'</select></label>'
    def link(d,label):return '<a class="joblink" href="/?'+e(s.urlencode(dict(view='attendance',day=d,team=sel)))+'">'+label+'</a>'
    out=f'<h2>{first:%b %d, %Y} – {days[-1]:%b %d, %Y}</h2>'
    out+='<form method=get><input type=hidden name=view value=attendance>'+s.field('day','Week containing','date',focus)+picker+'<button>Show week</button>'+link(first-timedelta(days=7),'Previous week')+link(date.today(),'This week')+link(first+timedelta(days=7),'Next week')+'</form>'
    dialogs=[]
    def popup(title,label,body):
        key='att'+str(len(dialogs))
        dialogs.append(f'<dialog class="otbox att143" id="{key}" aria-labelledby="{key}title"><button type=button data-close>Close</button><h3 id="{key}title">{title}</h3>{body}</dialog>')
        return f'<button type=button class="otpick" data-popup="{key}" aria-haspopup="dialog" aria-label="{title}">{label}</button>'
    def hidden(d):return s.field('day','','hidden',d)+s.field('team','','hidden',sel,'')
    rows=[];totals=[Counter() for _ in days];vac=[]
    for r in operators(s,c):
        u=r['id'];cells=[];counts=Counter()
        for i,d in enumerate(days):
            if sel and shifts.assigned(c,u,d)!=sel:
                cells.append('');continue
            status,button=cell(s,c,r,str(d),sel,form,popup)
            cells.append(button);counts[status]+=1;totals[i][status]+=1
        if not counts:continue
        present=sum(counts[k] for k in states[1:6])
        rows.append([e(r['name'])+'<br><small>'+e(r['dept'])+'</small>',*cells,f'<b>{present} in</b><br>{sum(counts[k] for k in away)} away'])
        if not ge(c,u):continue
        for year in sorted({d.year for d in days}):
            allowance=c.execute('select days from allowances where uid=? and year=?',(u,year)).fetchone()
            used=future=0
            for rec in c.execute("select day,status,vacmins from attendance where uid=? and status in ('Vacation',?) and substr(day,1,4)=?",(u,hourly,str(year))):
                n=480 if rec['status']=='Vacation' else rec['vacmins']
                if rec['day']<=str(date.today()):used+=n
                else:future+=n
            days_allowed=allowance[0] if allowance else 15
            amount=units(days_allowed*480)
            if role==s.SUPV:
                fields=hidden(focus)+s.field('operator','','hidden',u)+s.field('year','','hidden',year)+s.field('days','Annual days','number',days_allowed,'min=0 max=366 step=1 required')
                amount=popup(e(r['name'])+f' · {year}',amount+' · Edit',form('vac143','Save allowance',fields))
            vac.append((e(r['name']),str(year),amount,units(used),units(future),units(days_allowed*480-used-future)))
    weekly=sum(totals,Counter())
    out+='<p>Select a cell to edit. A dash means unmarked. Select a day to mark unmarked operators present.</p>'
    rows.append(['<b>Days present</b>']+[str(sum(t[k] for k in states[1:6])) for t in totals]+[str(sum(weekly[k] for k in states[1:6]))])
    grid=s.table('Operator|'+'|'.join(d.strftime('%a %d') for d in days)+'|Week',rows)
    for d,t in zip(days,totals):
        title=d.strftime('%a %d')
        body='<p>'+e(sel or 'All shifts')+' · '+str(t['Unmarked'])+' unmarked</p>'
        if d<=date.today() and t['Unmarked']:body+=form('present143','Mark all present',hidden(d)+'<p>Only unmarked operators in this view will change.</p>')
        else:body+='<p>Bulk attendance is available for unmarked operators today or earlier.</p>'
        grid=grid.replace('<th>'+title+'</th>','<th>'+popup(d.strftime('%A, %b %d'),title,body)+'</th>')
    out+='<div class="otweek attgrid">'+grid+'</div><h3>Weekly totals · operator days</h3>'+s.table('|'.join(states),[[str(weekly[k]) for k in states]])
    if vac:out+=s.fold('Vacation balances · GE employees','<p>One vacation day equals 8 hours. The default annual allowance is 15 days (120 hours). Future bookings reduce remaining days. Supervisors enter annual allowances from ADP.</p>'+s.table('Operator|Year|Allowance|Used|Booked ahead|Remaining',vac))
    return out+''.join(dialogs)
