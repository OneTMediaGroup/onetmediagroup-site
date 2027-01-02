import attendance
import shifts as roster
from datetime import date,datetime,timedelta
from html import escape as e
from collections import defaultdict
import time

def duration(seconds):
    h,r=divmod(seconds,3600)
    m,s=divmod(r,60)
    return (f'{h}h ' if h else '')+f'{m}m'+(f' {s}s' if s else '')

def total(rows):
    return [sum(row[i] for row in rows) for i in range(7)]

def screen(s,c,q,form):
    def arg(k,default=''):return q.get(k,[default])[0]
    now=int(time.time())
    today=date.today()
    selected=arg('shift','All shifts')
    options138=('All shifts',*roster.times(c,today))
    s.check(selected in options138)
    picker='<label>Shift<select name=shift>'+''.join(f'<option {"selected" if k==selected else ""}>{k}</option>' for k in options138)+'</select></label>'
    dept=arg('dept')
    periods={'Today':(today,today),'Yesterday':(today-timedelta(days=1),)*2,'This week':(today-timedelta(days=today.weekday()),today)}
    preset=arg('range','Yesterday')
    if preset in periods:first,last=periods[preset]
    else:first,last=date.fromisoformat(arg('from')),date.fromisoformat(arg('to'))
    out='<a href="/?view=labour">← Shift report</a><h2>Labour overview</h2>'
    users={r['id']:r for r in c.execute('select * from users order by name') if s.cfg.base(c,r)==s.OP}
    options=''.join(f'<option {"selected" if d==dept else ""}>{e(d)}</option>' for d in sorted({r['dept'] for r in users.values()}))
    out+='<form class="filters112" method="get"><input type=hidden name=view value=labour><input type=hidden name=overview value=1>'+picker+'<label>Home department<select name=dept><option value="">All departments</option>'+options+'</select></label>'
    out+=''.join(f'<button name=range value="{p}" class="{"chosen136" if p==preset else ""}">{p}</button>' for p in periods)
    out+=s.field('from','From','date',first)+s.field('to','To','date',last)+'<button name=range value=Custom>Apply dates</button></form>'
    targets=[]
    if first>last:return out+'<p>Choose an end date on or after the start date.</p>'
    out+=f'<h3>{first:%b %d, %Y} – {last:%b %d, %Y} · {selected} · {e(dept or "All departments")}</h3>'
    records=defaultdict(lambda:defaultdict(list))
    def stamp(d):return int(datetime.combine(d,datetime.min.time()).timestamp())
    def tm(t):return datetime.fromtimestamp(t).strftime('%b %d %H:%M:%S')
    sql="""select l.*,w.panel,w.area from labour l left join work w on w.id=l.work
           where l.began<? and (l.ended is null or l.ended>?) order by l.began,l.id"""
    if first>today:return out+'<p>No shifts have started for these dates.</p>'
    enddate=min(last,today)
    entries=list(c.execute(sql,(min(now,stamp(enddate+timedelta(days=2))),stamp(first))))
    ots=defaultdict(dict)
    for r in c.execute('select * from overtime where day between ? and ? ',(str(first),str(enddate))):
        ots[r['day']][r['uid']]=(60*r['minutes'],r['hh'])
    marks=defaultdict(dict)
    for r in c.execute('select * from attendance where day between ? and ?',(str(first),str(enddate))):
        marks[r['day']][r['uid']]=r
    days=set(ots)|set(marks)
    byday=defaultdict(list)
    for x in entries:
        lo=max(first,datetime.fromtimestamp(x['began']).date()-timedelta(days=1))
        hi=min(enddate,datetime.fromtimestamp(x['ended'] or now).date())
        while lo<=hi:
            days.add(str(lo));byday[str(lo)].append(x);lo+=timedelta(days=1)
    for day in sorted(days):
        clocks=roster.times(c,day)
        grouped={u:[] for u in set(ots[day])|set(marks[day])}
        for x in byday[day]:grouped.setdefault(x['uid'],[]).append(x)
        for u,items in grouped.items():
            if u not in users or dept and users[u]['dept']!=dept:continue
            shift=roster.assigned(c,u,day)
            extra,hh=ots[day].get(u,(0,clocks[shift]))
            if extra:shift=next((k for k,v in clocks.items() if v==hh),shift)
            if selected!='All shifts' and selected!=shift:continue
            base=int(datetime.fromisoformat(day+' '+hh).timestamp())
            start=base+s.MARGIN
            regular=base+roster.duration(c,day,hh)-s.MARGIN
            if start>=now:continue
            limit=min(now,regular+extra)
            tomorrow=date.fromisoformat(day)+timedelta(days=1)
            nextclock=roster.start(c,u,tomorrow)
            nr=c.execute('select hh from overtime where day=? and uid=?',(str(tomorrow),u)).fetchone()
            nextbase=int(datetime.fromisoformat(str(tomorrow)+' '+(nr[0] if nr else nextclock)).timestamp())
            limit=min(limit,nextbase+s.MARGIN)
            if limit<=start:continue
            items=[x for x in items if x['began']<limit and (x['ended'] or now)>start]
            mark=marks[day].get(u)
            if not items and not extra and (not mark or mark['status'] in attendance.away):continue
            left,right=attendance.bounds(mark,day,hh,start,limit)
            vac=attendance.window(mark,day,hh,regular)
            missing=0
            cursor=start
            prod=other=brk=worked=0
            lines=[]
            def gap(a,b):
                nonlocal missing
                for lo,hi in attendance.gaps(a,b,left,right,vac):
                    missing+=hi-lo
                    lines.append((tm(lo),tm(hi),'<b class="missing">Unaccounted</b>','—',duration(hi-lo)))
            for x in items:
                a=max(cursor,x['began']);b=min(limit,x['ended'] or now)
                if b<=a:continue
                if a>cursor:gap(cursor,a)
                kind=x['kind']
                if kind in (s.BREAK,s.LUNCH):brk+=b-a
                else:
                    worked+=max(0,b-max(regular,a))
                    if kind=='Production':prod+=b-a
                    else:other+=b-a
                label=x['area'] if kind=='Production' and x['area'] else kind
                lines.append((tm(a),tm(b),e(label),e(' · '.join(filter(None,[x['panel'],x['ref']])) or '—'),duration(b-a)))
                cursor=b
            if cursor<limit:gap(cursor,limit)
            if vac:
                lines.append((tm(vac[0]),tm(vac[1]),'Vacation','—',duration(vac[1]-vac[0])))
                lines.sort(key=lambda line:(line[0][:6]!=tm(start)[:6],line[0]))
            elapsed=prod+other+brk+missing
            if limit>=regular and (not mark or mark["status"]=="Present"):targets.append(max(0,regular-start-3600))
            metrics=[elapsed,prod,other,brk,elapsed-prod-other-brk,extra,worked]
            records[users[u]['dept']][u].append((day+' · '+shift+' '+hh+(' · '+mark['status'] if mark else ''),metrics,lines))
    flat=[m for group in records.values() for shifts in group.values() for _,m,_ in shifts]
    if not flat:return out+'<p>No operator entries or approved OT for this shift and date range.</p>'
    sums=total(flat)
    if len(targets)==len(flat):out+=f"<p>Regular production target <b>{duration(sum(targets))}</b> · Allows one hour of breaks per shift before OT.</p>"
    count=sum(map(len,records.values()))
    titles=['Expected tracking','Production','Other work','Breaks','Unaccounted','OT approved','OT worked']
    cards=[('Operators',str(count))]+list(zip(titles,map(duration,sums)))
    out+='<div class="metrics136">'+''.join(f'<div><span>{k}</span><b>{v}</b></div>' for k,v in cards)+'</div>'
    out+=f'<p>{len(flat)} operator shifts · Recorded including breaks <b>{duration(sums[0]-sums[4])}</b>. Expected tracking excludes 15 minutes at each end and counts only elapsed time.</p>'
    out+='<p>Attendance adjusts expected time. Recorded entries are retained. Unmarked shifts use entries or approved OT. OT worked counts recorded work in the approved extension, excluding breaks. It is already included in production and other work.</p>'
    def summary(name,values):
        return '<span class="line136">'+e(name)+''.join('<span>'+e(k)+'<b>'+duration(v)+'</b></span>' for k,v in zip(titles,values) if k not in ('Breaks','Expected tracking'))+'</span>'
    def expand(heading,content):
        return f"<details><summary>{heading}</summary>{content}</details>"
    for department,group in sorted(records.items()):
        body=''
        for u,shifts in sorted(group.items(),key=lambda item:users[item[0]]['name']):
            detail=''
            for day,m,lines in shifts:
                detail+=f'<h4>{day} · Expected {duration(m[0])} · Breaks {duration(m[3])}</h4>'+s.table('Start|Stop|Activity|Panel or note|Time',lines)
            body+=expand(summary(users[u]['name'],total([m for _,m,_ in shifts])),detail)
        out+=expand(summary(department+' ('+str(len(group))+')',total([m for shifts in group.values() for _,m,_ in shifts])),body)
    return '<div class="overview136">'+out+'</div>'
