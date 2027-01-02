import attendance
import shifts
import overview as labour_overview
"""PanelFlow 110. Standard-library WSGI application for a single plant."""
import admin as cfg
import base64
from email.utils import formataddr
import csv, hashlib, hmac, html, io, json, os, re, secrets, smtplib, sqlite3, ssl, sys, threading, time
from pathlib import Path
from datetime import date, datetime
from email.message import EmailMessage
from http.cookies import SimpleCookie
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server, WSGIServer
from socketserver import ThreadingMixIn

class PilotHTTP(ThreadingMixIn,WSGIServer):
    daemon_threads=True
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(15)
        return sock,addr

ROOT=Path(__file__).resolve().parent
DB=Path(os.getenv('PF_DB',ROOT/'plant.sqlite3')).absolute()
GATE=os.getenv('PF_GATE','')
PORT=int(os.getenv('PF_PORT','8765'))
MAIL=os.getenv('PF_MAIL','preview')
OPS=['Kitting (Warehouse)','Mounting','Wire making','Pre-wiring','Panel wiring','ITP','FAT','Cleanup','QA','Rework','Packing']
SUP=['Engineering','Quality','Production']
ROLES=['Plant Admin','Program Manager','Manager','Supervisor','Operator','Engineer','Quality Representative','Production Representative','Responder','Viewer']
ADMIN,PM,MGR,SUPV,OP=ROLES[:5]
def check(ok,msg='Access denied'):
    if not ok: raise ValueError(msg)
def conn():
    c=sqlite3.connect(DB,timeout=8)
    c.row_factory=sqlite3.Row
    c.execute('pragma foreign_keys=on')
    return c
def one(c,q,*p):return c.execute(q,p).fetchone()
def get(c,table,i):
    r=one(c,'select * from '+table+' where id=?',i)
    check(r,'Record unavailable. Refresh and try again.')
    return r
def audit(c,user,msg):c.execute('insert into history(ts,actor,msg) values(?,?,?)',(int(time.time()),user,msg))
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def ident(s):
    check(re.fullmatch('[A-Za-z0-9_.@-]{1,100}',s),'Invalid employee identifier')
    return s
def email(s):
    check(not s or re.fullmatch(r'[a-zA-Z0-9._+%-]+@[a-zA-Z0-9.-]+\.[A-Za-z]{2,}',s),'Invalid email address')
    return s
def init(admin):
    check(not DB.exists(),'Database already exists. Use the normal start command.')
    with conn() as c:
        c.executescript("""
create table users(id text primary key,name text,role text,dept text,email text,active integer,version integer default 1);
create table projects(id text primary key,name text,pm text,backup text,manager text,eng text,route text,bmin integer default 30,mmin integer default 60,version integer default 1);
create table panels(id text primary key,project text references projects,job text,serial text unique,doors integer,wires integer,devices integer,fat integer,start text,end text,due text,finished integer default 0,version integer default 1);
create table work(id integer primary key,panel text references panels,area text,status text,crew text default '[]',notes text default '',returnto text,version integer default 1,unique(panel,area));
create table cars(id integer primary key,work integer references work,dept text,issue text,reporter text,owner text,status text,answer text default '',created integer,backup integer,escalate integer,version integer default 1);
create table history(id integer primary key,ts integer,actor text,msg text);
create table mail(id integer primary key,car integer,event text,recipient text,body text,status text,unique(car,event,recipient));
create table sessions(id text primary key,uid text,expires integer,csrf text,mode text);
create table tickets(id text primary key,uid text,expires integer);
""")
        c.execute('insert into users values(?,?,?,?,?,1,1)',(ident(admin),'Plant Administrator',ADMIN,'Projects',''))
        audit(c,admin,'Initialized empty plant')
    with conn() as c:cfg.migrate(c,OPS,SUP,ROLES);schema(c)
def ticket(uid):
    check(not GATE,'Local access disabled')
    with conn() as c:
        check(get(c,'users',uid)['active'])
        token=secrets.token_urlsafe(24)
        c.execute('delete from tickets where uid=? or expires<?',(uid,time.time()))
        c.execute('insert into tickets values(?,?,?)',(digest(token),uid,int(time.time())+600))
        return token
def bump(c,t,r,**changes):
    c.execute('update '+t+' set '+','.join(k+'=?' for k in changes)+',version=version+1 where id=?',(*changes.values(),r['id']))
def context(c,w):
    p=get(c,'panels',w['panel'])
    return p,get(c,'projects',p['project'])
def notify(c,z,event,to,detail=''):
    w=get(c,'work',z['work']);p,g=context(c,w)
    for uid in set(to) or {''}:
        u=one(c,'select * from users where id=? and active=1',uid)
        addr=u['email'] if u else ''
        body=f"CAR #{z['id']} · {g['name']} · {p['id']} · {w['area']}\n{z['dept']} · {event}\n{z['issue']}\n{detail}\n"+os.getenv('PF_URL','')+'/?view=cars'
        body=cfg.value(c,'intro')+'\n'+body
        state=('Pending' if MAIL=='smtp' else 'Preview') if addr else 'No contact'
        c.execute('insert or ignore into mail(car,event,recipient,body,status) values(?,?,?,?,?)',(z['id'],event,addr or uid or 'Unassigned',body,state))
def tick(c,now):
    for z in c.execute("select * from cars where status='Awaiting acknowledgment' and backup<=?",(now,)).fetchall():
        p,g=context(c,get(c,'work',z['work']))
        for k,recipient in [('backup','backup'),('escalate','manager')]:
            if z[k]<=now and not one(c,'select 1 from mail where car=? and event=?',z['id'],k):
                notify(c,z,k,[g[recipient]])
                audit(c,'System',f"CAR #{z['id']} · {k} notification queued")
def worker():
    while True:
        try:
            with conn() as c:
                c.execute('begin immediate');tick(c,time.time())
                m=one(c,"select * from mail where status='Pending' order by id limit 1") if MAIL=='smtp' else None
                if m:c.execute("update mail set status='Sending' where id=?",(m['id'],))
            if m:
                try:
                    msg=EmailMessage();msg['From']=formataddr((cfg.value(c,'sender'),email(os.environ['PF_FROM'])));msg['To']=email(m['recipient'])
                    msg['Subject']=('PanelFlow · '+m['event']) if m['car'] is None else f"PanelFlow CAR #{m['car']} | {m['event']}";msg.set_content(m['body'])
                    with smtplib.SMTP(os.environ['PF_SMTP'],int(os.getenv('PF_SMTP_PORT','587')),timeout=12) as smtp:
                        smtp.starttls(context=ssl.create_default_context())
                        if os.getenv('PF_USER'):smtp.login(os.environ['PF_USER'],os.environ['PF_PASSWORD'])
                        smtp.send_message(msg)
                    state='Sent'
                except Exception: state='Review delivery'
                with conn() as c:c.execute('update mail set status=? where id=?',(state,m['id']))
        except Exception as ex:print('Background job requires review',type(ex).__name__,flush=True)
        time.sleep(1 if MAIL=='smtp' else 10)

from urllib.parse import urlencode
IDS={'sales':'Sales order','po':'Customer PO','catalog':'Catalogue number','revision':'Drawing revision','folder':'Job folder reference','instructions':'Special instructions'}
FLAGS={'crate':'Crating','witness':'Customer witness test','hipot':'HIPOT testing','ce':'CE','ul':'UL'}
DOCS=['Instruction manual','Drawings and BOM','Certifications / calibration','Boxed and labelled fuses']
BREAK='Break'
LUNCH='Lunch'
MARGIN=15*60  # excluded seconds at each end of the shift
OTHER=['Device inspection','Panel inspection','Meeting','Training','Transitioning work','Waiting for materials','Troubleshooting','Out-of-standard task']
REWORK=['Manufacturing rework','Engineering rework','Customer rework']
def current(c,uid):
    return one(c,'select * from labour where uid=? and ended is null',uid)
def clock(c,uid,val,num,existing):
    r=current(c,uid)
    check(num('prior')==(r['id'] if r else 0),'Activity changed. Refresh My Work.')
    request=None;kind=val('kind');ref=val('ref',False);w=None;task=why=jobpanel=taskgroup=None
    now=int(time.time())
    if r:check(now>=r['began'],'Check server time')
    if kind=='Production' or kind in REWORK:
        w=existing('work')
        check(uid in json.loads(w['crew']) and w['status'] in ('Assigned','In progress'),'Check assignment')
        if kind=='Production' and w['area']!='Pre-wiring':ref=''
        if kind=='Production' and one(c,'select 1 from devices where work=?',w['id']):
            check(devices.reserved(c,w['id'],uid,ref),'Select an available device first.')
        if kind=='Production':check(w['area']!='Rework','Select a rework category')
        if kind=='Customer rework':
            request=num('request');x=get(c,'customer',request)
            check(x['panel']==w['panel'] and not x['closed'] and not get(c,'panels',w['panel'])['finished'],'Choose an open request for this panel.')
            ref=customer.label(x)
        if w['status']=='Assigned':bump(c,'work',w,status='In progress')
    elif kind in (BREAK,LUNCH):check(r and r['kind'] not in (BREAK,LUNCH))
    elif kind=='Stop':check(r)
    else:
        check(kind in OTHER)
        if kind=='Out-of-standard task':
            task=val('task');why=val('why');jobpanel=val('jobpanel')
            panel=get(c,'panels',jobpanel)
            check(not panel['finished'] and max(len(task),len(why))<=400,'Select an open panel and use 400 characters per field.')
            if r and r['kind'] in (BREAK,LUNCH) and val('resumeid',False):
                prev=one(c,'select * from labour where uid=? and id<? order by id desc limit 1',uid,r['id'])
                check(prev and prev['id']==num('resumeid') and (prev['task'],prev['why'],prev['jobpanel'])==(task,why,jobpanel))
                taskgroup=prev['taskgroup'] or prev['id']
            ref=panel['job']+' · '+task+' · '+why
    wid=w['id'] if w else None
    check(not r or r['kind']!=kind or r['work']!=wid or (kind=='Production' and r['ref']!=ref) or (request and r['customer']!=request),'Already timing this activity')
    if r:c.execute('update labour set ended=? where id=?',(now,r['id']))
    if kind!='Stop':
        c.execute('insert into labour(uid,work,kind,began,ref,task,why,jobpanel,taskgroup,customer) values(?,?,?,?,?,?,?,?,?,?)',(uid,wid,kind,now,ref,task,why,jobpanel,taskgroup,request))
    audit(c,uid,'Labour · '+kind+(' · '+w['panel']+' / '+w['area'] if w else ''))
def logtable(c,uid,name):
    rs=c.execute('select l.*,w.panel,w.area from labour l left join work w on w.id=l.work '+('where uid=? ' if uid else '')+'order by ended is null desc,l.id desc limit 100',(uid,) if uid else ())
    def stamp(t):return datetime.fromtimestamp(t).strftime('%b %d · %H:%M:%S')
    rows=[]
    for x in rs:
        d=(x['ended'] or int(time.time()))-x['began']
        rows.append((name(x['uid']),e(x['panel'] or '—'),e(x['area'] if x['kind']=='Production' else x['kind']),stamp(x['began']),stamp(x['ended']) if x['ended'] else badge('Running'),f'{d//3600}:{d//60%60:02}:{d%60:02}',e(x['ref'])))
    return table('Employee|Panel|Activity|Start|Stop|H:MM:SS|Reference',rows)
def clockscreen(c,uid,form,name):
    r=current(c,uid)
    def button(kind,label):
        return form('clock',label,field('prior','','hidden',r['id'] if r else 0)+field('kind','','hidden',kind))
    out='<div class="clock112">'
    now=int(time.time())
    for plan in c.execute('select * from overtime where uid=? and minutes>0 and day>=?',(uid,str(date.today()-timedelta(days=1)))):
        began=int(datetime.fromisoformat(plan['day']+' '+plan['hh']).timestamp())
        end=began+shifts.duration(c,plan['day'],plan['hh'])+plan['minutes']*60
        if began<=now<end:
            out+='<p><b>Overtime scheduled · Shift ends '+datetime.fromtimestamp(end).strftime('%b %d at %H:%M')+'</b> · Select Break as needed. Stop your timer when finished.</p>'
    if r:
        w=get(c,'work',r['work']) if r['work'] else None
        label=(w['panel']+' · '+w['area']+' · ' if w else '')+r['kind']
        if r['kind'] in ('Production','Customer rework') and r['ref']:label+=' · '+r['ref']
        out+='<section><strong>'+e(label)+'</strong><b id="elapsed" data-seconds="'+str(int(time.time())-r['began'])+'"></b>'
        if r['kind'] not in (BREAK,LUNCH):out+=button(BREAK,'Break')+button(LUNCH,'Lunch')
        else:
            prev=one(c,'select * from labour where uid=? and id<? order by id desc limit 1',uid,r['id'])
            if prev and (not prev['customer'] or not get(c,'customer',prev['customer'])['closed']):
                old=get(c,'work',prev['work']) if prev['work'] else None
                if old and prev['kind']=='Production' and one(c,'select 1 from devices where work=?',old['id']) and not devices.reserved(c,old['id'],uid,prev['ref']):pass
                elif not old or (old['status']=='In progress' and uid in json.loads(old['crew'])):
                    out+=form('clock','Resume '+(e(old['panel']) if old else e(prev['kind'])),field('prior','','hidden',r['id'])+field('kind','','hidden',prev['kind'])+field('ref','','hidden',prev['ref'])+field('request','','hidden',prev['customer'] or '')+(field('resumeid','','hidden',prev['id'])+''.join(field(k,'','hidden',prev[k]) for k in ('task','why','jobpanel')) if prev['jobpanel'] else ''),old)
        out+=button('Stop','Stop my time')+'</section><p>Switching activities ends your previous entry. Signing out leaves the timer running.</p>'
    else:out+='<strong>No active timer</strong> · Choose an assigned job below or record another activity.'
    out+=fold('Other activities',form('clock','Switch activity' if r else 'Start activity',field('prior','','hidden',r['id'] if r else 0)+choices('kind',OTHER[:-1],'Activity')+field('ref','Job, cart or task and reason','text','','')))
    panels=[('','Choose a panel')]+[(x['id'],x['project']+' · '+x['job']+' · '+x['id']) for x in c.execute('select * from panels where finished=0 order by project,id')]
    taskfields=field('prior','','hidden',r['id'] if r else 0)+field('kind','','hidden','Out-of-standard task')+select('jobpanel',panels,'Project / job / panel').replace('<select ','<select required ')+field('task','What are you doing?','text','','required maxlength=400')+field('why','Why is it needed?','text','','required maxlength=400')
    out+=fold('Out-of-standard task','<p>Starting this task stops your current activity. Finished tasks of at least 5 minutes appear on the weekly log.</p>'+form('clock','Start task',taskfields))
    return out+'</div>'+fold('My recent time · server time',logtable(c,uid,name))

from datetime import timedelta
def stamp112(t):return datetime.fromtimestamp(t).isoformat(' ',timespec='seconds') if t else ''
def duration112(n):
    h,r=divmod(int(n),3600);m,s=divmod(r,60)
    return f'{h}:{m:02}:{s:02}'
def entries(c,q):
    now=int(time.time())
    dates=[q.get(k,[''])[0] for k in ('from','to')]
    for d in dates:
        if d:date.fromisoformat(d)
    check(not all(dates) or dates[0]<=dates[1],'Check date range')
    result=[]
    for row in c.execute("""select l.*,u.name,r.name reviewer,w.area,p.id panel,p.job,p.project from labour l join users u on u.id=l.uid left join users r on r.id=l.reviewby left join work w on w.id=l.work left join panels p on p.id=coalesce(l.jobpanel,w.panel) order by l.began desc,l.id desc"""):
        x=dict(row);day=stamp112(x['began'])[:10]
        x['day']=day
        if day<dates[0] or dates[1] and day>dates[1]:continue
        n=(x['ended'] or now)-x['began'];x['seconds']=n
        k=x['kind']
        x['group']='Break' if k in (BREAK,LUNCH) else 'Production' if k=='Production' else 'Rework' if k in REWORK else 'Inspection' if k.endswith('inspection') else 'Other activities'
        x['issue']='Check timer' if not x['ended'] and n>=43200 else 'Check duration' if x['ended'] and (n<=0 or n>=43200) else ''
        x['state']='Reviewed' if x['reviewby'] else 'Needs attention' if x['issue'] else 'Running' if not x['ended'] else 'Corrected' if x['reason'] else 'Recorded'
        if any(q.get(k,[''])[0] and q[k][0]!=x[k] for k in ('uid','project','kind','state','group')):continue
        if q.get('special',[''])[0] and not (k=='Out-of-standard task' and n>=300):continue
        result.append(x)
    return sorted(result,key=lambda x:(x['state']!='Needs attention',bool(x['ended'])))
def snapshot112(rows):
    return digest(str([(x['id'],x['version'],x['ended'],x['state']) for x in rows]))
def revise(c,uid,q,a,val,num):
    now=int(time.time())
    if a=='markbulk':
        rows=entries(c,q)
        check(snapshot112(rows)==val('snapshot'),'Results changed. Refresh before reviewing.')
        rows=[x for x in rows if x['state'] in ('Recorded','Corrected')]
    else:
        x=get(c,'labour',num('entry'))
        check(x['version']==num('ver') and str(x['ended'] or 0)==val('endkey'),'Entry changed. Refresh first.')
        rows=[x]
    for x in rows:
        i=x['id']
        if a=='fixhours':
            why=val('reason')
            start,end=[int(datetime.fromisoformat(val(k)).timestamp()) for k in ('begin','finish')]
            check(0<start<end<=now,'Check the times. End must be after start and cannot be in the future.')
            check(not one(c,'select 1 from labour where uid=? and id!=? and began<? and (ended is null or ended>?)',x['uid'],i,end,start),'This overlaps another entry for that employee.')
            c.execute('update labour set began=?,ended=?,reason=?,reviewby=null,reviewat=null,version=version+1 where id=?',(start,end,why,i))
            detail=f"Corrected {stamp112(x['began'])} – {stamp112(x['ended']) or 'running'} to {stamp112(start)} – {stamp112(end)} · {why}"
        else:
            check(x['ended'] and not x['reviewby'],'Check review status')
            c.execute('update labour set reviewby=?,reviewat=?,version=version+1 where id=?',(uid,now,i))
            detail='Reviewed'
        audit(c,uid,f"Labour #{i} · {get(c,'users',x['uid'])['name']} · {detail}")
def shiftview(c,q,form):
    latest=one(c,'select max(began) from labour')[0]
    day=date.fromisoformat(q.get('day',[date.fromtimestamp(latest).isoformat() if latest else date.today().isoformat()])[0]).isoformat()
    hh=q.get('shift',['08:00'])[0]
    check(re.fullmatch(r'\d\d:\d\d',hh))
    shift=int(datetime.strptime(day+' '+hh,'%Y-%m-%d %H:%M').timestamp())
    start=shift+MARGIN
    shift_end=shift+shifts.duration(c,day,hh)
    now=int(time.time())
    only=q.get('exceptions')==['1']
    period=q.get('period',['Day' if hh<'12:00' else 'Afternoon'])[0]
    check(period in stations.SHIFTS)
    ot={r['uid']:r['minutes']*60 for r in c.execute('select * from overtime where day=? and hh=? and minutes>0',(day,hh))}
    def tm(t):
        d=datetime.fromtimestamp(t)
        return d.strftime('%H:%M:%S')+(' (+1 day)' if d.date().isoformat()!=day else '')
    def dur(n):
        h,r=divmod(n,3600);m,s=divmod(r,60)
        return (f'{h}h ' if h else '')+f'{m}m'+(f' {s}s' if s else '')
    periodselect='<label>5S shift<select name=period>'+''.join('<option '+('selected' if t==period else '')+'>'+t+'</option>' for t in stations.SHIFTS)+'</select></label>'
    out='<form method=get class="filters112"><input type=hidden name=view value=labour>'+field('day','Work date','date',day)+field('shift','Shift start','time',hh)+periodselect+'<label><input type=checkbox name=exceptions value=1 '+('checked' if only else '')+'> Exceptions only</label><button>Show shift</button><a href="/?view=labour&day='+date.today().isoformat()+'&shift='+hh+'&period='+period+'">Today</a><a href="/?view=labour&detail=1">Entries &amp; exports</a><a href="/?view=labour&amp;tasks=1">Weekly task log</a><a href="/?view=labour&amp;panelhours=1">Panel labour</a></form>'
    out+=f'<p>Regular shift {hh} – {tm(shift_end)} · Tracking excludes the first and last 15 minutes once. Extra breaks count when selected. No automatic timer stops.</p>'
    ops={r['id']:r['name'] for r in c.execute('select * from users where active=1 order by name') if cfg.base(c,r)==OP}
    if ot and not only:out+='<p>'+e(' · '.join(ops.get(k,'Inactive operator')+' +'+dur(v)+' until '+tm(shift_end+v) for k,v in ot.items()))+'</p>'
    groups={}
    for x in c.execute("""select l.*,u.name,w.panel,w.area,w.notes,w.status from labour l join users u on u.id=l.uid left join work w on w.id=l.work where began<? and (ended is null or ended>?) order by u.name,l.began,l.id""",(min(now,shift_end+max(ot.values(),default=0)),start)):
        if x['began']<shift_end+ot.get(x['uid'],0):groups.setdefault(x['uid'],[]).append(x)
    marked={r['uid']:r for r in c.execute('select * from attendance where day=?',(day,)) if attendance.plan(c,r['uid'],day)[0]==hh}
    for k in set(ot)|set(marked):
        if now>start and k in ops:groups.setdefault(k,[])
    visible=0
    out+='<div class="day112"><div class="dayrow"><span>Operator</span><span>Production</span><span>Recorded</span><span>Unaccounted</span></div>'
    for uid,items in groups.items():
        end=shift_end+ot.get(uid,0)
        finish=end-MARGIN
        limit=max(start,min(now,finish))
        mark=marked.get(uid)
        left,right=attendance.bounds(mark,day,hh,start,limit)
        vac=attendance.window(mark,day,hh,shift_end-MARGIN)
        cursor=start;prod=gap=0;lines=[];flags=[]
        def missing(a,b):return (tm(a),tm(b),'<strong class="missing">Unaccounted</strong>','—',dur(b-a))
        for x in items:
            a=max(start,x['began'],cursor);b=min(limit,x['ended'] or limit)
            if b<=a:continue
            for lo,hi in attendance.gaps(cursor,a,left,right,vac):gap+=hi-lo;lines.append(missing(lo,hi))
            if x['kind']=='Production':prod+=b-a
            label=x['area'] if x['kind']=='Production' else x['kind']
            lines.append((tm(a),tm(b) if x['ended'] or limit==finish else 'Running',e(label),e(' · '.join(filter(None,[x['panel'],x['ref']])) or '—'),dur(b-a)))
            cursor=b
        for lo,hi in attendance.gaps(cursor,limit,left,right,vac):gap+=hi-lo;lines.append(missing(lo,hi))
        recorded=sum(max(0,min(limit,x['ended'] or limit)-max(start,x['began'])) for x in items) if mark else limit-start-gap
        if mark and any(max(x['began'],start)<min(x['ended'] or limit,limit) and (max(x['began'],start)<left or min(x['ended'] or limit,limit)>right) for x in items):flags.append('Check attendance')
        if vac:
            if any(x['began']<vac[1] and (x['ended'] or limit)>vac[0] for x in items):flags.append('Check vacation overlap')
            lines.append((tm(vac[0]),tm(vac[1]),'Vacation','—',dur(vac[1]-vac[0])))
            lines.sort(key=lambda line:('(+1 day)' in line[0],line[0]))
        if gap:flags.append('Unaccounted '+dur(gap))
        if now>=end:
            if any(not x['ended'] for x in items):flags.append('Timer still running')
            if end<=now<shift+86400:
                worked={x['work']:x for x in items if x['work'] and x['kind']=='Production'}
                for wid,x in worked.items():
                    held=[r[0] for r in c.execute('select tag from devices where work=? and owner=? and done is null',(wid,uid))]
                    if held:flags.append(x['panel']+' reserved · '+', '.join(held))
                    if x['status']=='In progress' and not x['notes'] and not one(c,'select 1 from labour where work=? and (ended is null or began>=?)',wid,end) and not one(c,'select 1 from devices where work=?',wid):
                        flags.append(x['panel']+' · '+x['area']+' · No handoff note')
        if only and not flags:continue
        visible+=1
        label=e(items[0]['name'] if items else ops[uid])
        if mark:label+='<br><small>'+e(mark['status'])+'</small>'
        if uid in ot:label+='<br><small>OT +'+dur(ot[uid])+' · Ends '+tm(end)+'</small>'
        if flags:label+='<br><small class="missing">'+e(' · '.join(flags))+'</small>'
        out+='<details><summary class="dayrow"><span>▸ '+label+'</span><span>'+dur(prod)+'</span><span>'+dur(recorded)+'</span><span class="'+('missing' if gap else 'clear')+'">'+dur(gap)+'</span></summary><p>Tracking '+tm(start)+' – '+tm(finish)+'</p>'+table('From|To|Activity|Panel or note|Time',lines)+'</details>'
    if not visible:out+='<p>'+('No operator exceptions in recorded entries.' if only else 'No entries for this shift.')+'</p>'
    out+='</div><p>Includes operators with attendance, entries or scheduled OT. Reservations and missing handoff notes reflect current work for the latest shift. Exports keep actual times.</p>'
    pending=[r[0] for r in c.execute("""select st.label from stations st join checks a on st.id=a.station where st.active and a.day=? and a.shift=? and a.phase='Opening' and not exists(select 1 from checks b where b.station=a.station and b.day=a.day and b.shift=a.shift and b.phase='Closing')""",(day,period))]
    if pending:
        out+='<p><a href="/?view=five&amp;shift='+period+'">5S · '+period+'</a> · Opened stations awaiting closing check · '+e(', '.join(pending))+'</p>'
    return out

def taskweek(c,q):
    selected=date.fromisoformat(q['week'][0]) if q.get('week') else date.today()
    start=selected-timedelta(days=selected.weekday())
    end=start+timedelta(days=5)
    data=[['Date','Employee','Task description','Reason','Elapsed (h:mm:ss)','Project','Job','Panel','Seconds']]
    rows=entries(c,{'from':[str(start)],'to':[str(end)],'kind':['Out-of-standard task']})
    groups={}
    for x in sorted(rows,key=lambda x:(x['began'],x['name'])):
        key=(x['uid'],x['day'],x['taskgroup'] or x['id'])
        if key not in groups:groups[key]=dict(x)
        else:
            groups[key]['seconds']+=x['seconds']
            groups[key]['ended']=x['ended']
    for x in groups.values():
        if x['ended'] and x['seconds']>=300:
            data.append([x['day'],x['name'],x['task'] or x['ref'],x['why'],duration112(x['seconds']),x['project'],x['job'],x['panel'],x['seconds']])
    return start,end,data

def taskview(c,q):
    start,end,data=taskweek(c,q)
    out='<a href="/?view=labour">← Operator day</a><h2>Weekly out-of-standard tasks</h2>'
    out+='<section>'+''.join(f'<a href="/?view=labour&amp;tasks=1&amp;week={start+timedelta(days=n)}">{label}</a>' for n,label in [(-7,'← Previous week'),(7,'Next week →')])+'<a href="/?view=labour&amp;tasks=1">This week</a></section>'
    out+=f'<p>{start} to {end} · Monday to Saturday · Finished tasks of 5 minutes or more</p>'
    out+='<section><b>'+str(len(data)-1)+' entries · '+duration112(sum(r[-1] for r in data[1:]))+' total</b>'+''.join(f'<a href="/?export=tasks{fmt}&amp;week={start}">Export {fmt.upper()}</a>' for fmt in ['xlsx','csv'])+'</section>'
    return out+table('|'.join(data[0][:-1]),[tuple(e(v) for v in r[:-1]) for r in data[1:]])

def panel_hours(c,q,export=False):
    params={k:q.get(k,[''])[0].strip() for k in ('from','to','project','find')}
    records=entries(c,{k:[v] for k,v in params.items() if k!='find'})
    cards={r['id']:json.loads(r['data']) for r in c.execute('select id,data from jobcards')}
    groups={}
    for x in records:
        if not x['panel'] or x['group']=='Break':continue
        card=cards.get(x['panel'],{})
        key=(x['project'],x['panel'],x['job'],card.get('sales',''),card.get('catalog',''))
        if params['find'].casefold() not in ' '.join(key).casefold():continue
        groups.setdefault(key,[]).append(x)
    data=[['Project','Panel','SAP job','Sales order','Catalogue','Operation','Activity','Reference','Hours','Seconds','Running timers']]
    out='<a href="/?view=labour">← Operator day</a><h2>Panel labour</h2>'
    options='<option value="">All projects</option>'+''.join('<option value="'+e(i)+'" '+('selected' if i==params['project'] else '')+'>'+e(n)+'</option>' for i,n in c.execute('select id,name from projects order by name'))
    out+='<form class="filters112"><input type=hidden name=view value=labour><input type=hidden name=panelhours value=1><label>Project<select name=project>'+options+'</select></label>'
    out+=field('find','Panel, job, sales order or catalogue','search',params['find'],'')+''.join(field(k,k.title(),'date',params[k],'') for k in ('from','to'))+'<button>Apply</button><a href="/?view=labour&amp;panelhours=1">Clear</a></form>'
    out+='<p>Finished entries by start date · Hours, minutes and seconds · Breaks and time without a linked panel are excluded.</p>'
    out+='<section>Device and PO details '+''.join('<a href="/?'+e(urlencode(dict(params,export='panelhours'+fmt)))+'">Export '+fmt.upper()+'</a>' for fmt in ('xlsx','csv'))+'</section>'
    lines=[];overall=0;running=0
    operations=[['Project','Panel','SAP job','Sales order','Catalogue','Operation','Production hours','Rework hours','Other hours','Total hours','Seconds','Running timers']]
    out+='<section>Operation totals '+''.join('<a href="/?'+e(urlencode(dict(params,export='panelhours'+fmt,level='operation')))+'">'+fmt.upper()+'</a>' for fmt in ('xlsx','csv'))+'</section>'
    order={area:i for i,area in enumerate(cfg.areas(c,'Production area'))}
    def summary(label,values,live):
        return '<summary class="hours127"><span>'+label+'</span>'+''.join('<span>'+duration112(v)+'</span>' for v in [*values,sum(values)])+'<span>'+str(live)+'</span></summary>'
    for key,rows in sorted(groups.items()):
        buckets={};steps={};totals=[0,0,0];live=0
        for r in rows:
            area=r['area'] or 'Panel task'
            k=(area,r['kind'],r['ref'] or '')
            pair=buckets.setdefault(k,[0,0])
            step=steps.setdefault(area,dict(times=[0,0,0],live=0,entries=[]))
            step['entries'].append(r)
            if r['ended'] is None:
                step['live']+=1;live+=1;pair[1]+=1;continue
            n=r['seconds'];pair[0]+=n
            col={'Production':0,'Rework':1}.get(r['group'],2)
            step['times'][col]+=n;totals[col]+=n
        for k,(seconds,n) in sorted(buckets.items()):
            data.append([*key,*k,round(seconds/3600,6),seconds,n])
        detail=[]
        for area,step in sorted(steps.items(),key=lambda item:order.get(item[0],999)):
            values=step['times']
            operations.append([*key,area,*[round(n/3600,6) for n in [*values,sum(values)]],sum(values),step['live']])
            if export:continue
            entries128=[]
            for r in sorted(step['entries'],key=lambda row:(row['began'],row['id'])):
                entries128.append((e(r['name']),e(r['kind']),e(r['ref'] or '—'),stamp112(r['began']),stamp112(r['ended']) or 'Running',duration112(r['seconds']) if r['ended'] is not None else '—'))
            detail.append('<details class="step128">'+summary(e(area),values,step['live'])+table('Operator|Activity|Device, PO or note|Start|Stop|Recorded',entries128)+'</details>')
        overall+=sum(totals);running+=live
        label=e(key[1])+'<br><small>'+e(key[0]+' · '+key[2])+'</small>'
        lines.append('<details>'+summary(label,totals,live)+'<p>Sales order '+e(key[3] or '—')+' · Catalogue '+e(key[4] or '—')+'</p><div class="hours127 ophead"><b>Operation</b><b>Production</b><b>Rework</b><b>Other</b><b>Total</b><b>Running</b></div>'+''.join(detail)+'</details>')
    if export:return operations if q.get('level')==['operation'] else data
    out+=f'<h3>{len(lines)} panels · {duration112(overall)} recorded · {running} running</h3>'
    return out+'<div class="roll127"><div class="hours127"><b>Panel / job</b><b>Production</b><b>Rework</b><b>Other</b><b>Total</b><b>Running</b></div>'+(''.join(lines) or '<p>No linked labour matches these filters.</p>')+'</div>'

def report112(c,q,form):
    if 'panelhours' in q:return panel_hours(c,q)
    if 'tasks' in q:return taskview(c,q)
    if 'detail' not in q:return shiftview(c,q,form)
    rows=entries(c,q)
    params={k:q[k][0] for k in ('from','to','project','uid','kind','group','state','special') if k in q}
    def pick(k,label,items):
        return '<label>'+label+'<select name="'+k+'"><option value="">All</option>'+''.join('<option value="'+e(i)+'" '+('selected' if params.get(k)==i else '')+'>'+e(t)+'</option>' for i,t in items)+'</select></label>'
    def opts(k,title,items):return pick(k,title,[(x,x) for x in items])
    filters=field('from','From','date',params.get('from',''),'')+field('to','To','date',params.get('to',''),'')
    filters+=pick('uid','Employee',c.execute('select distinct u.id,u.name from users u join labour l on u.id=l.uid order by u.name'))+pick('project','Project',c.execute('select id,name from projects order by name'))
    filters+=opts('group','Category',['Production','Rework','Inspection','Other activities','Break'])+opts('kind','Activity',['Production',BREAK,LUNCH]+OTHER+REWORK)+opts('state','Status',['Needs attention','Running','Recorded','Corrected','Reviewed'])
    filters+=pick('special','Task log',[('1','Out-of-standard ≥ 5 min')])
    out='<form method=get class="filters112"><input type=hidden name=view value=labour>'+filters+'<button>Apply</button><a href="/?view=labour">Clear</a></form>'
    out='<a href="/?view=labour">← Operator day</a>'+out.replace('<input type=hidden name=view','<input type=hidden name=detail value=1><input type=hidden name=view')
    out+='<section>'+''.join('<a href="/?'+e(urlencode(dict(params,export='labour'+fmt)))+'">Export '+fmt.upper()+'</a>' for fmt in ('csv','xlsx'))+'</section>'
    lines=[]
    for x in rows:
        hidden=''.join(field(k,'','hidden',v) for k,v in [('entry',x['id']),('ver',x['version']),('endkey',x['ended'] or 0)])
        actions=''
        def dt(k,t):return field(k,'Start' if k=='begin' else 'Stop','datetime-local',stamp112(t).replace(' ','T'),'step=1 required')
        actions+=fold('Correct times',form('fixhours','Save correction',hidden+dt('begin',x['began'])+dt('finish',x['ended'])+field('reason','Reason')))
        state=badge(x['state'])+('<br>'+e(x['reviewer'])+' · '+stamp112(x['reviewat']) if x['reviewby'] else '<br>'+x['issue'])
        detail=fold('Notes',e(' · '.join(filter(None,[x['ref'],x['reason']])))) if x['ref'] or x['reason'] else ''
        lines.append((e(x['name']),e(x['panel'] or '—')+'<br>'+e(x['area'] if x['kind']=='Production' else x['kind'])+detail,stamp112(x['began']),stamp112(x['ended']) or 'Running',duration112(x['seconds']) if x['ended'] else '<span data-running="'+str(x['seconds'])+'">'+duration112(x['seconds'])+'</span>',state,actions))
    return out+table('Employee|Panel / activity|Start|Stop|Elapsed|Review|Actions',lines)
def download112(c,q,send,headers,fmt):
    import zipfile
    data=[['Entry','Date','Employee','Project','Panel','Job','Operation','Category','Activity','Start','Stop','Seconds','Decimal hours','Status','Reviewer','Reviewed at','Reference','Correction reason']]
    for x in entries(c,q):
        data.append([x['id'],x['day'],x['name'],x['project'],x['panel'],x['job'],x['area'],x['group'],x['kind'],stamp112(x['began']),stamp112(x['ended']),x['seconds'] if x['ended'] else '',round(x['seconds']/3600,6) if x['ended'] else '',x['state'],x['reviewer'],stamp112(x['reviewat']),x['ref'],x['reason']])
    return spreadsheet(data,send,headers,fmt,'Labour')
def spreadsheet(data,send,headers,fmt,title):
    import zipfile
    headers.append(('Content-Disposition','attachment; filename='+title+'.'+fmt))
    if fmt=='csv':
        out=io.StringIO()
        csv.writer(out).writerows([["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for v in row] for row in data])
        return send('\ufeff'+out.getvalue(),typ='text/csv; charset=utf-8')
    buf=io.BytesIO()
    def cell(v):
        if isinstance(v,(int,float)):return f'<c><v>{v}</v></c>'
        return '<c t="inlineStr"><is><t>'+e(re.sub('[\\x00-\\x1f]',' ',v or ''))+'</t></is></c>'
    ns='http://schemas.openxmlformats.org/'
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="'+ns+'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        for path,kind,target in [('_rels/.rels','officeDocument','xl/workbook.xml'),('xl/_rels/workbook.xml.rels','worksheet','worksheets/sheet1.xml')]:
            z.writestr(path,f'<Relationships xmlns="{ns}package/2006/relationships"><Relationship Id="rId1" Type="{ns}officeDocument/2006/relationships/{kind}" Target="{target}"/></Relationships>')
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}spreadsheetml/2006/main" xmlns:r="{ns}officeDocument/2006/relationships"><sheets><sheet name="{title}" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{ns}spreadsheetml/2006/main"><cols><col min="1" max="18" width="24" customWidth="1"/></cols><sheetData>'+''.join('<row>'+''.join(map(cell,row))+'</row>' for row in data)+'</sheetData></worksheet>')
    return send(buf.getvalue(),typ='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

import overtime,crossover,customer,stations,inspection,sheets,devices,folderlink
def schema(c):
    c.execute('create table overtime(day text,hh text,uid text references users(id),minutes integer,primary key(day,hh,uid))')
    overtime.setup(c)
    shifts.setup(c)
    attendance.setup(c)
    customer.setup(c)
    stations.setup(c)
    inspection.setup(c)
    sheets.setup(c)
    devices.setup(c)
    c.execute('create table if not exists labour(id integer primary key,uid text references users(id),work integer references work(id),kind text,began integer,ended integer,ref text,customer integer references customer(id),taskgroup integer,task text,why text,jobpanel text references panels(id),reviewby text,reviewat integer,reason text,version integer default 1)')
    c.execute('create unique index if not exists single_timer on labour(uid) where ended is null')
    c.execute('create table if not exists jobcards(id text primary key references panels(id),data text,editor text,ts integer)')
    c.execute('create table if not exists signatures(id integer primary key,panel text references panels(id),task text,actor text,ts integer,result text,reason text)')
def cardfields(data):
    return '<fieldset><legend>Job card · optional at creation</legend>'+''.join(field(k,label,'text',data.get(k,''),'maxlength=500') for k,label in IDS.items())+''.join('<label>'+label+'<select name="'+k+'">'+''.join('<option '+('selected' if data.get(k)==x else '')+'>'+x+'</option>' for x in ['Pending','Yes','No'])+'</select></label>' for k,label in FLAGS.items())+'</fieldset>'
def savecard(c,pid,uid,val):
    data={k:val(k,False) for k in IDS}
    check(all(len(x)<=500 for x in data.values()),'Use 500 characters or fewer for each job card field')
    for k in FLAGS:
        data[k]=val(k,False) or 'Pending'
        check(data[k] in ('Pending','Yes','No'),'Check special requirements')
    c.execute('insert or replace into jobcards values(?,?,?,?)',(pid,json.dumps(data),uid,int(time.time())))
def signature(c,pid,task,uid,result,reason=''):
    c.execute('insert into signatures(panel,task,actor,ts,result,reason) values(?,?,?,?,?,?)',(pid,task,uid,int(time.time()),result,reason))
def cardlink(v,pid):
    return '<a class="joblink" href="/?'+e(urlencode(dict(view=v,card=pid)))+'">Job card</a>'
def showcard(c,p,g,work,cars,uid,role,v,form,name):
    pid=p['id']
    check((role==PM and uid in (g['pm'],g['backup'])) or role in (MGR,SUPV) or (role==OP and any(uid in json.loads(w['crew']) for w in work)))
    canedit=role==PM and not p['finished']
    row=one(c,'select * from jobcards where id=?',pid)
    data=json.loads(row['data']) if row else {}
    def stamp(r):return datetime.fromtimestamp(r['ts']).strftime('%Y-%m-%d %H:%M')
    out='<div class="card110"><section class="tools"><a href="/?view='+v+'">← Back to list</a><button type=button id=printjob>Print / Save PDF</button></section>'
    out+='<h2>'+e(g['name'])+' · '+e(pid)+'</h2>'
    facts={'SAP production order':p['job'],'Serial':p['serial'],'Expected completion':p['due'],'Doors':p['doors'],'Wires':p['wires'],'Devices':p['devices'],'FAT':'Required' if p['fat'] else 'No'}
    facts.update({label:data.get(k) or '—' for k,label in IDS.items()})
    out+='<dl>'+''.join('<div><dt>'+label+'</dt><dd>'+e(x)+'</dd></div>' for label,x in facts.items())+'</dl><h2>Special requirements</h2>'
    out+='<section>'+''.join('<span>'+label+' '+badge(data.get(k,'Pending'))+'</span>' for k,label in FLAGS.items())+'</section>'
    tags=[e(x[0])+(' · '+e(x[1]) if x[1] else '') for x in c.execute('select d.tag,d.location from devices d join work w on w.id=d.work where w.panel=? order by d.tag',(pid,))]
    if tags:out+=fold('Device tags · '+str(len(tags)),', '.join(tags))
    if row:out+='<p>Card details updated by '+name(row['editor'])+' · '+stamp(row)+'</p>'
    if canedit:out+=fold('Edit job card',form('editcard','Save card',cardfields(data)+field('reason','Reason for update'),p))
    if role in (PM,MGR,SUPV):
        out+='<h2>Customer rework</h2>'+customer.report(sys.modules[__name__],c,uid,role,form,p)
    if role in (SUPV,MGR):out+='<p class="tools"><a href="/?view=labour&amp;panelhours=1&amp;find='+e(urlencode({'p':pid})[2:])+'">View panel labour →</a></p>'
    sigs=list(c.execute('select * from signatures where panel=? order by id',(pid,)))
    last={r['task']:r for r in sigs}
    def signed(r):return name(r['actor'])+' · '+stamp(r) if r else '—'
    out+='<h2>Production sign-offs</h2>'+table('Operation|Status|Completed by · server time',[(e(w['area']),badge(w['status']),signed(last.get('work:'+str(w['id']))) if w['status']=='Complete' else '—') for w in work if w['area']!='Rework' or w['status']!='Waiting'])
    out+='<p>Earlier completions without a recorded sign-off show a dash.</p>'
    checks=[]
    for w in work:
        if w['area'] not in sheets.items:continue
        log=sheets.records(c,w['id'])
        state={'Assembly':'Awaiting assembly sign-off','Inspection':'Awaiting inspection','Rework':'Rework needed','Reinspection':'Awaiting reinspection','Accepted':'Accepted'}[sheets.stage(log)]
        if not log and w['status']=='Waiting':state='Not started'
        def latest(steps):
            x=next((r for r in reversed(log) if r['step'] in steps),None)
            if not x:return '—'
            result='Rejected' if 'Reject' in x['answers'] else x['step']
            return e(x['actor'])+'<br><small>'+result+' · '+e(x['stamp'][:16])+'</small>'
        link=''
        if w['status']!='Waiting' and (role in (SUPV,MGR) or (role==OP and (uid in json.loads(w['crew']) or any(x['uid']==uid for x in log) or (log and sheets.eligible(c,uid))))):
            link=f'<a class="joblink" href="/?view=sheets&amp;sheet={w["id"]}">Checklist</a>'
        checks.append((e(w['area']),'<strong class="missing">Rework needed</strong>' if state=='Rework needed' else badge(state),latest(('Assembly','Rework')),latest(('Inspection','Reinspection')),link))
    if checks:out+='<h2>Inspection records</h2>'+table('Operation|Checklist status|Assembly / rework|Inspection|',checks)
    docs=[]
    for i,label in enumerate(DOCS):
        key='doc:'+str(i)
        r=last.get(key)
        action=fold('Review',form('docsign','Confirm',field('item','','hidden',i)+choices('result',['Confirmed','N/A','Pending'],'Status')+field('reason','Reference or reason'),p)) if canedit else ''
        docs.append((label,badge(r['result'] if r else 'Pending'),signed(r),e(r['reason']) if r else '—',action))
    out+='<h2>Documentation</h2>'+table('Item|Status|Reviewed by|Reference|',docs)
    related=[r for r in cars if r['work'] in {w['id'] for w in work}]
    if related:out+='<h2>Linked CARs</h2>'+table('CAR|Department|Status',[(str(r['id']),e(r['dept']),badge(r['status'])) for r in related])
    return out+'<p>Use approved plant records for inspection and release. This card summarizes recorded activity.</p></div>'

WIRE_FLOW=('Wire making','Pre-wiring','Panel wiring')
def wire_steps(route):
    return [k for k in WIRE_FLOW if k in route]
def act(c,u,f):
    uid=u['id'];role=cfg.base(c,u);rights=cfg.profile(c,u);OPS=cfg.areas(c,'Production area');SUP=cfg.areas(c,'Support');ROLES=cfg.active_roles(c)
    def val(k,required=True):
        x=f.get(k,[''])[0].strip()
        check((x or not required) and len(x)<=(250000 if k in ('csv','tags','positions') else 2000),'Check '+k)
        return x
    def num(k):
        s=val(k);check(s.isascii() and s.isdigit() and len(s)<=8,'Invalid '+k);return int(s)
    def day(k):return date.fromisoformat(val(k)).isoformat()
    def user(k,roles):
        v=get(c,'users',val(k));check(v['active'] and cfg.base(c,v) in roles,'Check assigned contact');return v['id']
    def existing(t):
        r=get(c,t,val('id'));check(r['version']==num('version'),'Someone changed this record. Refresh before saving again.');return r
    a=val('action')
    if a in ('present143','vac143'):return attendance.batch(sys.modules[__name__],c,uid,role,a,val)
    if a=='attendance':return attendance.save(sys.modules[__name__],c,uid,role,val)
    if a in ('pattern139','retire139','regular139','shiftcover'):return shifts.save(sys.modules[__name__],c,uid,role,a,val)
    if a in ('takeunit','finishunit','releaseunit'):
        return devices.change(sys.modules[__name__],c,uid,role,a,val,num,existing)
    if a in ('issuechange','togglechange','sharehours'):
        return customer.change(sys.modules[__name__],c,uid,role,a,val,existing)
    if a in ('offerot','approveot','verbal','confirmot','declineot'):
        return overtime.save(sys.modules[__name__],c,uid,role,a,val)
    if a=='sharedfolder':
        check(role==ADMIN)
        r=existing('settings');check(r['id']=='drawings')
        path=val('location',False)
        folderlink.address(path)
        bump(c,'settings',r,value=path)
        return audit(c,uid,'Shared drawings folder updated' if path else 'Shared drawings folder removed')
    if a=='sheetsign':return sheets.save(sys.modules[__name__],c,u,val,num,existing)
    if a in ('newduty','retireduty','pattern','cover','clearcover'):
        return inspection.change(sys.modules[__name__],c,u,a,val,num,existing,f)
    if a in ('fivecheck','addstation','togglestation'):
        return stations.change(sys.modules[__name__],c,u,a,val,num,existing)
    if a=='deptstate':
        d=existing('departments')
        check(not d['active'] or not one(c,'select 1 from stations where dept=? and active',d['id']),'Retire active stations first.')
    if a=='clock':
        check(role==OP)
        return clock(c,uid,val,num,existing)
    if a in ('review','newdept','order','deptstate','newrole','permissions','rolestate','employee','sender','logo','resetlogo'):
        check(role==ADMIN)
        if a=='employee':attendance.setge(c,val('id'),'ge' in f)
        return audit(c,uid,cfg.manage(c,u,f,a,val,existing,bump,check,email,globals()['ROLES']))
    if a in ('staff','import'):
        check(role==ADMIN)
        data=[{k:val(k,k!='Email') for k in ['First','Last','SSO','Department','Role','Email']}] if a=='staff' else list(csv.DictReader(io.StringIO(val('csv'))))
        check(data,'No rows')
        for d in data:
            check(all(d.get(k) and d[k].strip() for k in ['First','Last','SSO','Department','Role']),'Use the employee template')
            check(d['Role'] in ROLES and d['Department'] in OPS+SUP+cfg.areas(c,'Directory') and d.get('Active','Yes') in ('Yes','No'),'Check department, role and Active')
            check(d['Role']!=ADMIN or a=='staff','Add administrators individually')
            c.execute('insert into users values(?,?,?,?,?,?,1)',(ident(d['SSO']),d['First']+' '+d['Last'],d['Role'],d['Department'],email(d.get('Email') or ''),int(d.get('Active','Yes')=='Yes')))
            if a=='staff':attendance.setge(c,ident(d['SSO']),'ge' in f)
            audit(c,uid,'Added '+d['SSO']+' · '+d['Role'])
        return
    if a=='toggle':
        check(role==ADMIN);r=existing('users');check(r['id']!=uid,'Cannot disable yourself')
        if r['active']:cfg.can_change(c,r['id'])
        else:check(r['role'] in ROLES and r['dept'] in OPS+SUP+cfg.areas(c,'Directory'),'Review retired role or department first.')
        bump(c,'users',r,active=1-r['active'])
        for t in ['sessions','tickets']:c.execute('delete from '+t+' where uid=?',(r['id'],))
        return audit(c,uid,('Disabled ' if r['active'] else 'Enabled ')+r['id'])
    if a in ('loadProjects','loadPanels'):
        check(role==PM)
        template='Projects' if a=='loadProjects' else 'Panels'
        rows=csv.DictReader(io.StringIO(val('csv').lstrip('\ufeff')))
        expected=[(ROOT/('PanelFlow-'+template+'.csv')).read_text().strip().split(',')]+([(ROOT/'PanelFlow-JobCards.csv').read_text().strip().split(',')] if template=='Panels' else [])
        if template=='Panels':expected += [expected[0][:-1],expected[1]+['DeviceTags']]
        check(rows.fieldnames in expected,'Use the '+template+' template headings')
        count=0
        for d in rows:
            count+=1
            check(None not in d and all(x is not None for x in d.values()),'Check columns')
            if a=='loadProjects':
                def contact(k):
                    found=c.execute('select id from users where lower(email)=lower(?) and active=1',(d[k].strip(),)).fetchall()
                    check(len(found)==1 and d[k].strip(),'Check '+k)
                    return found[0][0]
                check(contact('PMEmail')==uid,'Sign in as primary PM')
                route=[k for k in OPS if k not in ('FAT','Rework')] if d['Operations']=='Default' else d['Operations'].split('|')
                check(all(k in OPS and k not in ('FAT','Rework') for k in route),'Check operations')
                fields=dict(action='project',project=d['ProjectID'],name=d['Project'],backup=contact('BackupEmail'),manager=contact('EscalationEmail'),eng=contact('EngineeringEmail'))
            else:
                check(d['FAT'] in ('YES','NO'),'FAT requires YES or NO')
                g=get(c,'projects',d['ProjectID'])
                fields=dict(action='panel',id=g['id'],version=str(g['version']),panel=d['Panel'],job=d['Job'],serial=d['Serial'],doors=d['Doors'],wires=d['Wires'],devices=d['Devices'],due=d['ExpectedCompletion'])
                if 'DeviceTags' in d:
                    fields['tags']=d['DeviceTags'].replace('|',',')
                    if not fields['tags'].strip():fields['untagged']='on'
                for k in (*IDS,*FLAGS):fields[k]=d.get(k,'')
                if d['FAT']=='YES':fields['fat']='on'
            sub={k:[x] for k,x in fields.items()}
            if a=='loadProjects':sub['route']=route
            act(c,u,sub)
        check(count,'No rows supplied')
        return
    if a=='project':
        check(role==PM);route=[k for k in OPS if k in f.get('route',[]) and k not in ('FAT','Rework')]
        check(route and val('backup')!=uid,'Choose operations and another PM')
        c.execute('insert into projects(id,name,pm,backup,manager,eng,route) values(?,?,?,?,?,?,?)',(val('project'),val('name'),uid,user('backup',[PM]),user('manager',[MGR]),user('eng',['Engineer']),json.dumps(route)))
        return audit(c,uid,'Created project '+val('project'))
    if a in ('editcard','docsign'):
        p=existing('panels');g=get(c,'projects',p['project'])
        check(role==PM and uid in (g['pm'],g['backup']) and not p['finished'])
        reason=val('reason')
        if a=='editcard':
            savecard(c,p['id'],uid,val)
            detail='Updated job card'
        else:
            i=num('item');result=val('result')
            check(i<len(DOCS) and result in ('Confirmed','N/A','Pending'))
            signature(c,p['id'],'doc:'+str(i),uid,result,reason)
            detail=DOCS[i]+' · '+result
        c.execute('update panels set version=version+1 where id=?',(p['id'],))
        return audit(c,uid,p['id']+' · '+detail+' · '+reason)
    if a in ('panel','rules'):
        g=existing('projects')
        if a=='rules':
            check(role==MGR and g['manager']==uid)
            b=num('backupHours')*60+num('backupMinutes');m=num('managerHours')*60+num('managerMinutes')
            check(0<b<m and max(num('backupMinutes'),num('managerMinutes'))<60,'Manager notification must follow backup')
            bump(c,'projects',g,bmin=b,mmin=m)
            return audit(c,uid,f"{g['name']} · escalation minutes {b} / {m}")
        check(role==PM and uid in (g['pm'],g['backup']))
        pid=val('panel');fat=int('fat' in f);check(not fat or 'FAT' in OPS,'FAT is retired')
        area=devices.operation(json.loads(g['route']))
        tags=devices.parse_tags(val('tags',False),val('repeatok',False)=='yes')
        positions=json.loads(val('positions',False) or '{}')
        check(isinstance(positions,dict) and set(positions)<=set(tags) and all(isinstance(x,str) and len(x)<=120 for x in positions.values()),'Review device locations.')
        check(not tags or (area and area in OPS and 'untagged' not in f),'Device tags require Pre-wiring. Check the project operations and device tracking selection.')
        check(tags or not area or 'untagged' in f or 'devices' in f,'Enter device tags or select no device tracking.')
        count=len(tags) if tags else (num('devices') if val('devices',False) else 0)
        c.execute('insert into panels(id,project,job,serial,doors,wires,devices,fat,due) values(?,?,?,?,?,?,?,?,?)',(pid,g['id'],val('job'),val('serial'),num('doors'),num('wires'),count,fat,day('due')))
        savecard(c,pid,uid,val)
        route=json.loads(g['route'])+(['FAT'] if fat else [])
        for k in OPS:
            if k in route or k=='Rework':
                status='Awaiting assignment' if k in route and (k in globals()['OPS'][:5] or k==next(j for j in OPS if j in route)) else 'Waiting'
                if k in wire_steps(route)[1:]:status='Waiting'
                c.execute('insert into work(panel,area,status) values(?,?,?)',(pid,k,status))
        if tags:
            wid=one(c,'select id from work where panel=? and area=?',pid,area)[0]
            c.executemany('insert into devices(work,tag,location) values(?,?,?)',[(wid,t,positions.get(t,'').strip()) for t in tags])
        return audit(c,uid,'Created panel '+pid+' · '+str(len(tags))+' device tags')
    if a in ('slot','due','closeout'):
        p=existing('panels');g=get(c,'projects',p['project']);check(not p['finished'])
        if a=='slot':
            check(role==MGR);check(day('start')<=day('end'),'Finish precedes start')
            bump(c,'panels',p,start=day('start'),end=day('end'));detail=day('start')+' to '+day('end')
        elif a=='due':
            check(uid in (g['pm'],g['manager']) and role in (PM,MGR));detail=p['due']+' → '+day('due')+' · '+val('reason')
            bump(c,'panels',p,due=day('due'))
        else:
            check(role==MGR and 'confirm' in f)
            check(not one(c,"select 1 from work where panel=? and status!='Complete' and not (area='Rework' and status='Waiting')",p['id']),'Open operations remain')
            check(not one(c,"select 1 from cars z join work w on z.work=w.id where panel=? and z.status!='Closed'",p['id']),'Open CARs remain')
            bump(c,'panels',p,finished=1);detail='Production confirmed'
        return audit(c,uid,p['id']+' · '+a+' · '+detail)
    if a in ('assign','start','note','complete','report'):
        w=existing('work');p,g=context(c,w);crew=json.loads(w['crew']);area=w['area']
        check(not p['finished'] and w['status'] not in ('Complete','Waiting'),'Operation unavailable')
        check(role in (MGR,SUPV) or (role==OP and uid in crew))
        label=p['id']+' · '+area+' · '
        if a=='report':check(rights['report'])
        if a=='complete':check(rights['finish'])
        if a=='assign':
            check(role in (MGR,SUPV));ids=sorted(set(f.get('crew',[])))
            check(all(x['uid'] in ids for x in c.execute('select uid from labour where work=? and ended is null',(w['id'],))),'Stop active labour before removing crew')
            check(all(x[0] in ids for x in c.execute('select owner from devices where work=? and owner is not null and done is null',(w['id'],))),'Release reserved devices before removing crew.')
            for i in ids:
                v=get(c,'users',i);check(v['active'] and cfg.base(c,v)==OP)
            bump(c,'work',w,crew=json.dumps(ids),status=('In progress' if w['status']=='In progress' else 'Assigned') if ids else 'Awaiting assignment')
            detail=', '.join(crew)+' → '+', '.join(ids)
        elif a=='start':
            check(w['status']=='Assigned');bump(c,'work',w,status='In progress');detail='Started'
        elif a=='note':
            detail=val('note');bump(c,'work',w,notes=detail)
        elif a=='report':
            d=val('department');check(d in SUP)
            now=int(time.time())
            i=c.execute("insert into cars(work,dept,issue,reporter,status,created,backup,escalate) values(?,?,?,?,'Awaiting acknowledgment',?,?,?)",(w['id'],d,val('issue'),uid,now,now+60*g['bmin'],now+60*g['mmin'])).lastrowid
            z=get(c,'cars',i)
            recipients=[g['eng']] if d=='Engineering' else [v['id'] for v in c.execute('select * from users where active=1 and dept=?',(d,)) if cfg.base(c,v) in (d+' Representative','Responder')]
            notify(c,z,'Reported',recipients);notify(c,z,'PM copy',[g['pm']])
            bump(c,'work',w,notes=w['notes']);detail=f'CAR #{i} raised'
        else:
            check(not one(c,'select 1 from devices where work=? and done is null',w['id']),'Finish all listed devices first.')
            check(w['status']=='In progress' and 'confirm' in f,'Confirm the entire operation is finished')
            check(not one(c,"select 1 from cars where work=? and status!='Closed'",w['id']),'Resolve open CARs first')
            check(not one(c,'select 1 from labour where work=? and uid!=? and ended is null',w['id'],uid),'Another operator is timing this job. Ask them to stop first.')
            c.execute('update labour set ended=? where work=? and uid=? and ended is null',(int(time.time()),w['id'],uid))
            target=val('next',False);detail='Completed'
            if area=='Rework':target=w['returnto']
            chain=wire_steps(json.loads(g['route']))
            if area in chain[:-1] and target!='Rework':
                following=chain[chain.index(area)+1]
                check(not target or target==following,'Continue to '+following)
                target=following
            if target in chain[1:]:
                check(area==chain[chain.index(target)-1] or area=='Rework','Complete the previous wiring step first.')
            if target:
                check(target in OPS,'Operation retired')
                n=one(c,'select * from work where panel=? and area=?',p['id'],target)
                check(n and (n['status']=='Waiting' or (target=='Rework' or area=='Rework') and n['status']=='Complete'),'Destination changed or unavailable')
                note=val('correction',target=='Rework')
                bump(c,'work',n,status='Awaiting assignment',crew='[]',returnto=area if target=='Rework' else None,notes=note)
                detail+=' → '+target+' '+note
            else:check((area not in chain and any(t['status'] in ('Awaiting assignment','Assigned','In progress') for t in c.execute('select area,status from work where panel=?',(p['id'],)) if t['area'] in chain)) or not one(c,"select 1 from work where panel=? and area!='Rework' and status='Waiting'",p['id']),'Choose the next operation')
            signature(c,p['id'],'work:'+str(w['id']),uid,'Complete',detail)
            bump(c,'work',w,status='Complete')
        return audit(c,uid,label+detail)
    check(a in ('ack','reply','follow','accept'))
    z=existing('cars');w=get(c,'work',z['work']);p,g=context(c,w)
    detail=val('answer',a in ('reply','follow'))
    if a=='ack':
        check(z['status']=='Awaiting acknowledgment' and responder(c,u,z,g));bump(c,'cars',z,owner=uid,status='In progress')
    elif a=='reply':
        check(uid==z['owner'] and z['status'] in ('In progress','Follow-up requested'))
        bump(c,'cars',z,status='Response ready',answer=detail);notify(c,z,'Response '+str(z['version']),[z['reporter']],detail)
    else:
        check(uid==z['reporter'] and z['status']=='Response ready')
        bump(c,'cars',z,status='Closed' if a=='accept' else 'Follow-up requested',answer=detail if a=='follow' else z['answer'])
        notify(c,z,a+' '+str(z['version']),[z['owner']],detail)
    audit(c,uid,f"CAR #{z['id']} · {a} · {detail}")
def responder(c,u,z,g):
    return u['id']==g['eng'] if z['dept']=='Engineering' else u['dept']==z['dept'] and cfg.base(c,u) in ('Responder',z['dept']+' Representative')

def e(x):return html.escape(str(x if x is not None else ''))
def field(k,label='',typ='text',value='',extra='required'):
    return f'<label>{e(label or k.capitalize())}<input name="{k}" type="{typ}" value="{e(value)}" {extra}></label>'
def select(k,items,label='',multi=False):
    return '<label>'+e(label or k.capitalize())+'<select name="'+k+'" '+('multiple size="5"' if multi else '')+'>'+''.join('<option value="'+e(i)+'">'+e(v)+'</option>' for i,v in items)+'</select></label>'
def choices(k,items,label=''):return select(k,[(x,x) for x in items],label)
def box(k,text,yes=False):return '<label><input type=checkbox name="'+k+'" '+('checked' if yes else '')+'>'+e(text)+'</label>'
def table(cols,rows):
    return '<div class=wrap><table><thead><tr>'+''.join('<th>'+e(k)+'</th>' for k in cols.split('|'))+'</tr></thead><tbody>'+(''.join('<tr>'+''.join('<td>'+v+'</td>' for v in row)+'</tr>' for row in rows) or '<tr><td colspan=12>No matching records</td></tr>')+'</tbody></table></div>'
def fold(title,body):return '<details><summary>'+e(title)+'</summary>'+body+'</details>'
def badge(s):return '<span class="'+('warn' if s in ('Follow-up requested','Response ready','Behind','Overdue') else 'badge')+'">'+e(s)+'</span>'
def shell(content):
    return '''<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>PanelFlow</title><link rel=stylesheet href=/style.css><script defer src=/live.js></script><header><img src=/logo.webp alt="GE Vernova"><strong>PanelFlow</strong><span>V145 · Fictional demo</span></header>'''+content+'</html>'
def pages(role):
    opts={'floor':'Floor display','cars':'CAR queue'}
    if role==ADMIN:return {**{k:x[0] for k,x in cfg.STEPS.items()},'five':'Workstations','history':'Change history'}
    if role==OP:return {'mine':'My Work','five':'5S','inspections':'Inspection schedule','sheets':'Checklists',**opts}
    if role in (MGR,SUPV,PM):
        return {**({'projects':'My Projects'} if role==PM else {}),**({'board':'Production board','slot':'Slot Plan'} if role==MGR else {}),**({'assign':'Work Assignments','shifts':'Shift Management','attendance':'Attendance','labour':'Labour Reports','five':'5S','inspections':'Inspection schedule','sheets':'Checklists'} if role!=PM else {}),**opts,**({'board':'Production board'} if role!=MGR else {}),'history':'Change history'}
    return {'cars':'CAR queue','floor':'Floor display'} if role!=ROLES[-1] else {'floor':'Floor display'}
def render(c,u,csrf,q):
    uid=u['id'];role=cfg.base(c,u);rights=cfg.profile(c,u);OPS=cfg.areas(c,'Production area');SUP=cfg.areas(c,'Support');ROLES=cfg.active_roles(c);nav=pages(role);v=q.get('view',['setup' if role==ADMIN and not all(cfg.value(c,k)=='1' for k in cfg.STEPS) else next(iter(nav))])[0]
    check(v in nav or (role==ADMIN and v=='setup'))
    def form(a,label,body='',r=None):
        return '<form method=post>'+field('csrf','','hidden',csrf,'')+field('action','','hidden',a,'')+(field('id','','hidden',r['id'],'')+field('version','','hidden',r['version'],'') if r else '')+body+'<button>'+e(label)+'</button></form>'
    users={x['id']:x for x in c.execute('select * from users order by name')}
    def people(r):return [(i,x['name']) for i,x in users.items() if cfg.base(c,x)==r and x['active']]
    def name(i):return e(users[i]['name']) if i in users else '—'
    main='<nav>'+''.join('<a class="'+('on' if v==k else '')+'" href="/?view='+k+'">'+t+'</a>' for k,t in nav.items())+form('logout','Switch role')+'</nav><main><aside>'+folderlink.button(c)+name(uid)+' · '+e(u['role'])+' · <span id=live>Connected</span></aside><h1>'+nav.get(v,'Setup checklist')+'</h1>'
    if v=='attendance':return shell(main+attendance.screen(sys.modules[__name__],c,q,form,role)+'</main>')
    if v=='shifts':return shell(main+shifts.screen(sys.modules[__name__],c,role,form)+'</main>')
    if v in ('mine','labour') and 'ot' in q:
        return shell(main+overtime.screen(sys.modules[__name__],c,uid,role,q,form)+'</main>')
    if v=="labour" and "overview" in q:return shell(main+labour_overview.screen(sys.modules[__name__],c,q,form)+"</main>")
    if v=="labour":main+='<a class="joblink" href="/?view=labour&amp;overview=1">Labour overview</a>'
    if v in ('mine','labour','assign') and not ('card' in q or 'devicejob' in q):
        target='mine' if v=='mine' else 'labour'
        title='My OT availability' if v=='mine' else 'Weekly OT &amp; approvals'
        if role==OP and v=="mine":
            n,a,hh=overtime.records(c,date.today()).get((uid,str(date.today())),(0,0,""))
            if n or a:title+=" · Today · "+overtime.status(n,a,hh)+(f" {overtime.hours(a)} h" if a else "")
        if role in (MGR,SUPV):
            pending=c.execute("select count(*) from verbal where state='Pending'").fetchone()[0]
            if pending:title+=f" · {pending} pending"
        main+=f'<a class="joblink" href="/?view={target}&amp;ot={date.today()}">{title}</a>'
    if v in ('mine','assign') and 'devicejob' in q:
        return shell(main+devices.screen(sys.modules[__name__],c,uid,role,v,q,form,name)+'</main>')
    if v=='sheets':return shell(main+sheets.screen(sys.modules[__name__],c,q,form,uid,role)+'</main>')
    if v=='inspections':return shell(main+inspection.screen(sys.modules[__name__],c,q,form,uid,role)+'</main>')
    if v=='mine' and 'card' not in q:main+=inspection.screen(sys.modules[__name__],c,q,form,uid,role,True)
    if v=='five':return shell(main+stations.screen(sys.modules[__name__],c,q,role,form)+'</main>')
    if v in ('projects','labour') and 'card' not in q:
        if 'customer' in q:
            main+='<a href="/?view='+v+'">← Back</a><h2>Customer rework</h2><p>Totals combine completed labour entries across operators. Running timers are separate.</p><a href="/?export=customerxlsx">Export Excel</a>'
            return shell(main+customer.report(sys.modules[__name__],c,uid,role,form)+'</main>')
        main+='<p><a href="/?view='+v+'&amp;customer=1">Customer rework →</a></p>'
    if v=='labour':return shell(main+report112(c,q,form)+'</main>')
    if 'card' in q:
        p=get(c,'panels',q['card'][0])
        work=list(c.execute('select * from work where panel=? order by id',(p['id'],)))
        related=c.execute('select z.* from cars z join work w on z.work=w.id where w.panel=?',(p['id'],))
        main=main.split('<h1>')[0]+'<h1>Digital job card</h1>'
        return shell(main+showcard(c,p,get(c,'projects',p['project']),work,related,uid,role,v,form,name)+'</main>')
    if v in ('floor','mine','board','assign','cars','staff','history','slot','projects'):
        main+='<section><input type=search id=q placeholder="Search visible rows" aria-label="Search">'+('<select id=area aria-label="Department"><option value="">All departments</option>'+''.join('<option>'+k+'</option>' for k in OPS)+'</select>' if v in ('floor','assign','mine') else '')+'</section>'
    if v in ('board','history') and role==MGR:
        main+='<p><a href="/?export='+v+'">Export full '+nav[v].lower()+' CSV</a></p>'
    if role==ADMIN:
        if v=='departments':main+='<aside>'+e(backup_status)+'</aside>'+fold('Admin tools','<a href="/?view=setup">Setup checklist</a>')
        def setting(k):return get(c,'settings',k)
        def pick(k,label,opts,current):
            return '<label>'+e(label)+'<select name="'+k+'">'+''.join('<option'+(' selected' if opt==current else '')+'>'+e(opt)+'</option>' for opt in opts)+'</select></label>'
        def edit_user(r):
            return fold('Edit',form('employee','Save profile',field('name','Name',value=r['name'])+field('email','Email','email',r['email'],'')+pick('dept','Department',cfg.areas(c,'Directory')+SUP+OPS,r['dept'])+pick('role','Role',ROLES,r['role'])+box('ge','GE employee (vacation eligible)',attendance.ge(c,r['id'])),r))
        done=[k for k in cfg.STEPS if cfg.value(c,k)=='1']
        if v=='setup':
            main+='<p>'+('Setup complete' if len(done)==6 else str(len(done))+' of 6 reviewed')+'</p>'
            main+=table('Step|What to review|Workspace|Progress',[(e(title),e(hint),'<a href="/?view='+k+'">Open</a>',form('review','✓ Reviewed · reopen' if k in done else 'Mark reviewed','',setting(k))) for k,(title,hint) in cfg.STEPS.items()])
        elif v in cfg.STEPS and v not in done:
            main+='<section class="setup"><a href="/?view=setup">← Back to setup checklist</a> '+e(cfg.STEPS[v][1])+'</section>'
        if v=='departments':
            main+=fold('Add department',form('newdept','Add',field('name')+choices('kind',['Production area','Support'],'Type')))
            for kind in ('Production area','Support','Directory'):
                rows=[]
                for r in c.execute('select * from departments where kind=? order by active desc,position,id',(kind,)):
                    move=''
                    if r['active'] and kind=='Production area':
                        j=OPS.index(r['id'])
                        for delta,label in [(-1,'↑'),(1,'↓')]:
                            if 0<=j+delta<len(OPS):move+=form('order',label,field('move','','hidden',delta,''),r)
                    rows.append((e(r['id']),badge('Active' if r['active'] else 'Retired'),'<div class="sort">'+move+'</div>',form('deptstate','Retire' if r['active'] else 'Restore','',r)))
                main+='<h2>'+kind+'</h2>'+table('Department|Status|Order|Action',rows)
            main+='<p>Drag a row or use the arrows. Order sets the sequence for new project selections. Existing work stays in place. Support departments use active responders. Engineering uses the project contact.</p>'
        if v=='roles':
            def perms(r=None):
                return pick('base','Workspace type',globals()['ROLES'][1:],r['base'] if r else OP)+box('report','Report CAR',r is None or r['report'])+box('finish','Complete operation',r is None or r['finish'])
            main+='<p>Workspace type sets access. The two floor permissions apply to Operators, Supervisors and Managers. Saving permissions signs affected users out.</p>'
            main+=fold('Add role',form('newrole','Add role',field('name')+perms()))
            rows=[]
            for r in c.execute('select * from roles order by active desc,id'):
                count=sum(x['role']==r['id'] for x in users.values())
                edit=fold('Permissions',form('permissions','Save permissions',perms(r),r)) if r['active'] and r['id']!=ADMIN else ''
                rows.append((e(r['id']),e(r['base']),str(count),', '.join(k for k in ['report','finish'] if r[k]) or '—',edit,form('rolestate','Retire' if r['active'] else 'Restore','',r) if r['id']!=ADMIN else 'Protected'))
            main+=table('Role|Workspace type|Employees|Floor actions|Edit|Status',rows)
        if v=='branding':
            main+='<p>Choose a PNG, JPEG or WebP image. The header uses the same logo for everyone.</p>'+form('logo','Save logo','<input type=file id=picture accept="image/png,image/jpeg,image/webp" required><input type=hidden name=image><span id=feedback></span>',setting('logo'))+form('resetlogo','Restore original logo','',setting('logo'))
        if v=='mail':
            main+=fold('Notification settings',form('sender','Save settings',field('sender','Sender name',value=cfg.value(c,'sender'))+field('intro','Opening line',value=cfg.value(c,'intro')),setting('sender')))
            main+='<p>IT manages the sending address and mail connection. Managers set escalation times in Slot Plan.</p>'
        if v=='links':
            main+='<h2>Wire lists &amp; drawings</h2><p>Set one main folder for all workspaces. Use an HTTPS folder link for one-click access, or a network path such as &#92;&#92;server&#92;Jobs or T:&#92;Jobs. Leave blank to hide the button.</p>'
            main+=form('sharedfolder','Save folder',field('location','Shared folder address','text',cfg.value(c,'drawings'),'size="62" maxlength="2000"'),setting('drawings'))+'<h2>Workspaces</h2>'
            main+=table('Workspace|Access|Link',[(e(title),e(note),'<a target="_blank" rel="noopener" href="/?view='+k+'">Open</a> <button type="button" data-copy="'+k+'">Copy link</button>') for k,title,note in [('floor','Floor display','Choose a department or open My Work'),('cars','CAR queue','Response actions depend on role'),('assign','Supervisor','Work Assignments'),('projects','Program Manager','My Projects'),('board','Management','Production board'),('setup','Admin','Setup checklist')]])
            main+='<p>Local links work only on this machine. Use the approved HTTPS address for network access.</p>'
    if v=='staff':
        main+=f'<p>{sum(1 for x in users.values() if x["active"])} active employees</p>'
        main+=fold('Add employee',form('staff','Save employee',field('First')+field('Last')+field('SSO','Employee ID')+field('Email','Email','email','','')+choices('Department',cfg.areas(c,'Directory')+SUP+OPS)+choices('Role',sorted(ROLES,key=lambda k:(k!=OP,k==ADMIN,k)))+box('ge','GE employee (vacation eligible)')))
        main+=fold('Import employees',form('import','Import CSV','<label>Paste employee CSV with header<textarea name=csv required></textarea></label>'))
        for flag in (1,0):
            t=table('Employee|Department|Role|Email|Profile|Access',[(name(i),e(x['dept']),e(x['role']),e(x['email']),edit_user(x),form('toggle','Deactivate' if flag else 'Reactivate','',x) if i!=uid else 'Current user') for i,x in users.items() if x['active']==flag])
            main+=t if flag else fold('Inactive employees',t)
    if v=='mail':
        main+='<p>'+('Email delivery off · Preview only' if MAIL!='smtp' else 'SMTP enabled')+'</p>'+table('CAR|Event|Recipient|Status|Message',[(str(m['car'] or '—'),e(m['event']),e(m['recipient']),e(m['status']),fold('View',e(m['body']))) for m in c.execute('select * from mail order by id desc limit 300')])
    if v=='history':
        main+=table('Time · server|Employee|Change',[(datetime.fromtimestamp(h['ts']).isoformat(' '),name(h['actor']) if h['actor'] in users else 'System',e(h['msg'])) for h in c.execute('select * from history order by id desc limit 500')])
    projects={x['id']:x for x in c.execute('select * from projects')}
    panels={x['id']:x for x in c.execute('select * from panels order by due')}
    tasks={w['id']:w for w in c.execute('select * from work')}
    cars=list(c.execute("select * from cars order by status='Closed',id desc"))
    if v=='projects':
        main+=fold('New project',form('project','Create project',field('project','Project ID / WBS')+field('name','Customer / project')+select('backup',[(i,n) for i,n in people(PM) if i!=uid],'Backup PM')+select('manager',people(MGR),'Escalation manager')+select('eng',people('Engineer'),'Engineering')+'<fieldset><legend>Required operations</legend>'+''.join('<label><input type=checkbox name=route checked value="'+k+'">'+k+'</label>' for k in OPS if k not in ('FAT','Rework'))+'</fieldset>'))
        for typ in ('Projects','Panels'):
            main+=fold('Import '+typ,form('load'+typ,'Import '+typ,'<label>Paste CSV including header<textarea name=csv required></textarea></label>'))
        rows=[]
        for g in projects.values():
            if uid not in (g['pm'],g['backup']):continue
            add=field('panel')+field('job','SAP job')+field('serial')+''.join(field(k,'','number',0,'min=0 required') for k in ('doors','wires'))+field('due','Expected completion','date')+ (box('fat','FAT required') if 'FAT' in OPS else '')
            area=devices.operation(json.loads(g['route']))
            if area:add+=devices.entry(area)
            else:add+='<p>Device tags are available for projects with Pre-wiring.</p>'
            add+=cardfields({})
            rows.append((e(g['name']),name(g['pm']),name(g['backup']),fold('Add panel',form('panel','Save panel',add,g))))
        main+=table('Project|PM|Backup|Panels',rows)
    if v in ('board','slot','projects'):
        rows=[]
        for pid,p in panels.items():
            g=projects[p['project']]
            if v=='projects' and uid not in (g['pm'],g['backup']):continue
            work=[w for w in tasks.values() if w['panel']==pid]
            status='Complete' if p['finished'] else 'Behind' if (p['end'] or p['due'])<date.today().isoformat() else 'Open'
            ops=', '.join(w['area'] for w in work if w['status'] not in ('Complete','Waiting')) or '—'
            controls=fold('Details',e(f"{p['doors']} doors · {p['devices']} devices · {p['wires']} wires")+'<br>'+'<br>'.join(e(w['area']+' · '+w['status']) for w in work))
            if role!=PM or uid in (g['pm'],g['backup']):controls=cardlink(v,pid)+controls
            if not p['finished']:
                if v=='slot':controls+=fold('Plan',form('slot','Save dates',field('start','Start','date',p['start'])+field('end','Target finish','date',p['end']),p))
                if uid in (g['pm'],g['manager']):controls+=fold('Change commitment',form('due','Confirm change',field('due','Expected completion','date',p['due'])+field('reason'),p))
                if v=='board' and role==MGR:controls+=fold('Closeout',form('closeout','Confirm',box('confirm','All operations complete'),p))
            rows.append((e(pid)+'<br>'+e(p['job']),e(g['name']),badge(status),e(ops),e(p['start'] or '—'),e(p['end'] or '—'),e(p['due']),controls))
        main+=table('Panel / job|Project|Status|Open stages|Start|Target finish|Commitment|Actions',rows)
        if v=='slot':
            for g in projects.values():
                if g['manager']==uid:
                    fields=''.join(field(k+'Hours',k+' hours','number',g[t]//60,'min=0 required')+field(k+'Minutes','Minutes','number',g[t]%60,'min=0 max=59 required') for k,t in [('backup','bmin'),('manager','mmin')])
                    main+=fold(g['name']+' · Escalation rules',form('rules','Save for new CARs','Both intervals run from creation.'+fields,g))
    active=current(c,uid) if role==OP else None
    if v=='mine':main+=clockscreen(c,uid,form,name)
    if v=='assign':
        overview=crossover.load(c,cars);extra=[]
        main+='<section class="crosstools"><label><input type="checkbox" id="onlywip"> WIP only</label><button type="button" id="expandwip">Expand visible rows</button><a href="/?view=labour">Review crew time →</a></section>'
    if v in ('floor','assign','mine'):
        rows=[]
        for w in tasks.values():
            crew=json.loads(w['crew']);p=panels[w['panel']];g=projects[p['project']]
            if w['status'] in ('Waiting','Complete') or v=='mine' and uid not in crew:continue
            actions=cardlink(v,p['id']) if role in (SUPV,MGR) or (role==OP and uid in crew) else ''
            tracked=one(c,'select 1 from devices where work=?',w['id'])
            if v in ('mine','assign') and w['area']=='Pre-wiring' and tracked:
                actions+=f' <a class="joblink" href="/?view={v}&amp;devicejob={w["id"]}">Devices</a>'
                pending=one(c,'select count(*) from devices d where work=? and owner is null and done is null and exists(select 1 from handoffs where device=d.id)',w['id'])[0]
                if pending and v=='mine':actions+=f' <strong class="wip">{pending} WIP</strong>'
            if v in ('mine','assign') and w['area'] in sheets.items:actions+=f''' <a href="/?view=sheets&sheet={w['id']}">Checklist</a>'''
            if v=='assign':
                picks=''.join('<label><input type=checkbox name=crew value="'+e(i)+'" '+('checked' if i in crew else '')+'>'+e(n)+'</label>' for i,n in people(OP))
                actions+=fold('Assign',form('assign','Save crew',picks,w))
            if v=='assign' or role==OP and uid in crew:
                if role==OP:
                    prior=field('prior','','hidden',active['id'] if active else 0)
                    if active and active['work']==w['id'] and active['kind']=='Production':actions+=badge('Timing now')
                    elif w['area']!='Rework' and not tracked:actions+=form('clock','Switch to job' if active else 'Start work',prior+field('kind','','hidden','Production'),w)
                    actions+=customer.operator(sys.modules[__name__],c,w,prior,form)
                    actions+=fold('Internal rework',form('clock','Start rework',prior+choices('kind',REWORK[:2],'Charge to')+field('ref','PO or reference','text','',''),w))
                elif w['status']=='Assigned':actions+=form('start','Start operation','',w)
                actions+=fold('Work notes',form('note','Save note',field('note'),w))
                if rights['report'] and SUP:actions+=fold('Report CAR',form('report','Submit CAR',choices('department',SUP)+field('issue'),w))
                if rights['finish'] and w['status']=='In progress':
                    targets=[t['area'] for t in tasks.values() if t['area'] in OPS and t['panel']==w['panel'] and (t['status']=='Waiting' or t['area']=='Rework' and t['status']=='Complete')]
                    chain=wire_steps(json.loads(g['route']))
                    if w['area'] in chain[:-1]:
                        targets=[chain[chain.index(w['area'])+1]]+(['Rework'] if 'Rework' in targets else [])
                    else:
                        targets=[k for k in targets if k not in chain[1:]]
                    dest=choices('next',targets if w['area'] in chain[:-1] else ['']+targets,'Next operation') if w['area']!='Rework' else 'Return to '+e(w['returnto'])
                    actions+=fold('Complete operation',form('complete','Confirm completion',dest+field('correction','Rework instructions / handoff','text','','')+box('confirm','This entire step is finished for everyone'),w))
            info=fold('Note',e(w['notes'])) if w['notes'] else ''
            for z in cars:
                if z['work']==w['id'] and z['status']!='Closed':info+=f'<a href="/?view=cars#car{z["id"]}">CAR {z["id"]} '+badge(z['status'])+'</a>'
            if v=='assign':
                info,body=crossover.render(overview,w,name)
                extra.append((w['id'],body))
            rows.append((e(p['id'])+'<br>'+e(g['name']),e(p['job']),e(w['area']),badge(w['status']),', '.join(map(name,crew)) or '—',info,actions))
        main+=crossover.table(rows,extra) if v=='assign' else table('Panel / project|Job|Department|Status|Assigned to|Notes|Actions',rows)
    if v=='cars':
        rows=[]
        for z in cars:
            w=tasks[z['work']];p=panels[w['panel']];g=projects[p['project']];s=z['status'];actions=''
            if s=='Awaiting acknowledgment' and responder(c,u,z,g):actions=form('ack','Take ownership','',z)
            if s in ('In progress','Follow-up requested') and z['owner']==uid:actions=form('reply','Respond',field('answer'),z)
            if s=='Response ready' and z['reporter']==uid:actions=form('accept','Accept and close','',z)+form('follow','Request follow-up',field('answer','Reason'),z)
            rows.append((f'<b id="car{z["id"]}">#{z["id"]}</b>',e(p['id'])+' · '+e(w['area']),e(z['dept']),badge('Overdue' if s=='Awaiting acknowledgment' and time.time()>=z['backup'] else s),name(z['owner']),e(z['issue'])+'<br>'+e(z['answer']),actions))
        main+=table('CAR|Panel|Support|Status|Owner|Issue / response|Actions',rows)
    return shell(main+'</main>')

def idle(role):
    return 900 if role==ADMIN else 300 if role==OP else 43200 if role=='Viewer' else 1800

def display(c):
    rows=[tuple(e(v) for v in r) for r in c.execute("select p.id,p.job,w.area,w.status from work w join panels p on p.id=w.panel where w.status not in ('Waiting','Complete') and not p.finished order by w.area,p.id")]
    return shell('<main data-display="1"><h1>Floor display</h1><aside>'+folderlink.button(c)+'Read only · <a href="/">Sign in to work</a></aside><select id=area aria-label="Department"><option value="">All departments</option>'+''.join('<option>'+e(k)+'</option>' for k in cfg.areas(c,'Production area'))+'</select><div id="board">'+table('Panel|Job|Department|Status',rows)+'</div></main>')

# Hosted fictional demo: an explicit HTTPS origin keeps host/origin checks intact.
DEMO_ORIGIN=os.getenv('PF_DEMO_ORIGIN','')
if DEMO_ORIGIN:
    from urllib.parse import urlsplit
    _origin=urlsplit(DEMO_ORIGIN)
    if (_origin.scheme!='https' or not _origin.hostname or _origin.username or
        _origin.password or _origin.path or _origin.query or _origin.fragment or
        _origin.netloc!=_origin.hostname):
        raise ValueError('PF_DEMO_ORIGIN must be an HTTPS origin without a path or port')

def app(env,start):
    headers=[('Cache-Control','no-store'),('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"),('X-Content-Type-Options','nosniff'),('Referrer-Policy','same-origin')]
    def send(body='',code='200 OK',typ='text/html; charset=utf-8'):
        start(code,headers+[('Content-Type',typ)])
        return [body if isinstance(body,bytes) else body.encode()]
    path=env['PATH_INFO'];post=env['REQUEST_METHOD']=='POST'
    def redirect():
        headers.append(('Location','/'))
        return send('','303 See Other')
    try:
        check(env['REQUEST_METHOD'] in ('GET','POST'))
        identity=''
        if GATE:
            check(len(GATE)>=32 and hmac.compare_digest(env.get('HTTP_X_PF_GATE',''),GATE))
            identity=ident(env.get('HTTP_X_PF_USER',''))
        else:check(env['HTTP_HOST']==_origin.netloc if DEMO_ORIGIN else env['HTTP_HOST'] in (f'127.0.0.1:{PORT}',f'localhost:{PORT}'))
        if path=='/locked':
            return send(shell('<main><h1>Session ended</h1>End your corporate session before leaving. <a href="/">Continue with corporate sign-in</a></main>'))
        if path=='/logo.webp':
            with conn() as c:logo=cfg.value(c,'logo')
            if logo:return send(base64.b64decode(logo.split(',',1)[1]),typ='image/png')
        if path in ('/style.css','/live.js','/logo.webp'):
            return send((ROOT/path[1:]).read_bytes(),typ={'/style.css':'text/css','/live.js':'application/javascript','/logo.webp':'image/webp'}[path])
        check(path in ('/','/revision','/active','/display'))
        check(path=='/' or (path=='/active')==post)
        f={}
        if post:
            n=int(env.get('CONTENT_LENGTH') or 0);check(0<n<=650000)
            f=parse_qs(env['wsgi.input'].read(n).decode(),max_num_fields=500)
        cookie=SimpleCookie();cookie.load(env.get('HTTP_COOKIE',''))
        sid=digest(cookie['pfdemo145'].value if 'pfdemo145' in cookie else '')
        now=int(time.time())
        with conn() as c:
            c.execute('begin immediate' if post or GATE else 'begin')
            session=one(c,'select * from sessions where id=? and expires>? and mode=?',sid,now,bool(GATE))
            if session and GATE and session['uid']!=identity:session=None
            floor_id=digest('display'+sid)
            if path=='/display':
                grant=one(c,'select * from sessions where id=? and mode=? and expires>?',floor_id,2+bool(GATE),now)
                if not grant or (GATE and grant['uid']!=identity):return redirect()
                owner=get(c,'users',grant['uid'])
                if not owner['active'] or cfg.base(c,owner) not in (OP,'Viewer'):return redirect()
                return send(display(c))
            if not session:
                if path=='/active':return send('Expired','401 Unauthorized','text/plain')
                if path=='/revision':return send('Expired','401 Unauthorized','text/plain')
                if not GATE:
                    check(DB.name=='fictional-demo.sqlite3' and PORT==8802 and one(c,'select value from demo_marker')[0]=='demo145')
                    if not post:
                        key=secrets.token_urlsafe(32)
                        headers.append(('Set-Cookie','pfchoice145='+key+'; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if DEMO_ORIGIN else '')))
                        opts=''.join('<button name="demo" value="'+e(x['id'])+'">'+e(x['name'])+'<small>'+e(x['role'])+'</small></button>' for x in c.execute("select * from users where active=1 order by case id when '9001' then 0 when '2010' then 1 else 2 end,role,name"))
                        return send(shell('<main class="picker"><h1>Choose a test account</h1><p>Choose Sam Rivera → Inspection schedule to manage coverage.</p><form method=post action="/"><input type="hidden" name="choice" value="'+key+'">'+opts+'</form><p>Shared test demo · Use fictional records only. Changes are visible to other testers.</p></main>'))
                    check(env.get('HTTP_ORIGIN') in ((None,DEMO_ORIGIN) if DEMO_ORIGIN else (None,'null','http://'+env['HTTP_HOST'])) and 'demo' in f,'Use the same local address to choose your role.')
                    check('pfchoice145' in cookie and 'choice' in f and hmac.compare_digest(cookie['pfchoice145'].value.encode(),f['choice'][0].encode()),'Refresh the account picker and choose again.')
                    headers.append(('Set-Cookie','pfchoice145=; Max-Age=0; HttpOnly; SameSite=Strict; Path=/'))
                    identity=f['demo'][0]
                check(not (GATE and post),'Sign in again before saving')
                check(get(c,'users',identity)['active'])
                raw=secrets.token_urlsafe();sid=digest(raw)
                c.execute('delete from sessions where expires<=?',(now,))
                base=cfg.base(c,get(c,'users',identity))
                if base==OP:
                    c.execute('insert into sessions values(?,?,?,?,?)',(digest('display'+sid),identity,now+43200,'',2+int(bool(GATE))))
                c.execute('insert into sessions values(?,?,?,?,?)',(sid,identity,now+idle(base),secrets.token_urlsafe(),int(bool(GATE))))
                headers.append(('Set-Cookie','pfdemo145='+raw+'; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if GATE or DEMO_ORIGIN else '')))
                if post:
                    wanted=parse_qs(env['QUERY_STRING']).get('view',[''])[0]
                    if wanted in pages(cfg.base(c,get(c,'users',identity))) or (wanted=='setup' and get(c,'users',identity)['role']==ADMIN):
                        headers.append(('Location','/?view='+wanted));return send('','303 See Other')
                    return redirect()
                session=get(c,'sessions',sid)
            u=get(c,'users',session['uid']);check(u['active'])
            base=cfg.base(c,u)
            if path=='/revision' and env.get('HTTP_X_PAGE')!=digest(session['csrf']):return send('Changed','401 Unauthorized','text/plain')
            headers.append(('X-Remaining',str(session['expires']-now)))
            revision=str(one(c,'select max(id) from history')[0])+'.'+str(one(c,'select count(*) from mail')[0])
            if base==ADMIN:revision+='.'+digest(backup_status)[:12]
            if path=='/revision':return send(revision,typ='text/plain')
            if post:
                check(hmac.compare_digest(f.get('csrf',[''])[0],session['csrf']))
                c.execute('update sessions set expires=? where id=?',(now+idle(base),sid))
                if path=='/active':return send(str(idle(base)),typ='text/plain')
                if f.get('action')==['logout']:
                    c.execute('delete from sessions where id=?',(floor_id,))
                    c.execute('delete from sessions where id=?',(sid,))
                    if GATE:return send(shell('<main>PanelFlow session closed. End your corporate session before leaving this workstation.</main>'))
                    return redirect()
                if f.get('action',[''])[0] in ('fixhours',):
                    check(base in (SUPV,MGR))
                    q=parse_qs(env['QUERY_STRING'])
                    def value(k):
                        x=f.get(k,[''])[0].strip()
                        check(0<len(x)<=500,'Check '+k)
                        return x
                    revise(c,u['id'],q,f['action'][0],value,lambda k:int(value(k)))
                    headers.append(('Location','/?'+urlencode({**q,'view':['labour']},doseq=True)))
                    return send('','303 See Other')
                act(c,u,f)
                if f.get('action',[''])[0] in ('attendance','present143','vac143'):
                    headers.append(('Location','/?'+urlencode(dict(view='attendance',day=f['day'][0],team=f.get('team',[''])[0]))))
                    return send('','303 See Other')
                if f.get('action')==['shiftcover']:
                    headers.append(('Location','/?view=shifts'));return send('','303 See Other')
                back=parse_qs(env['QUERY_STRING'])
                if f.get('action',[''])[0] in ('offerot','approveot','verbal','confirmot','declineot'):
                    headers.append(('Location','/?'+urlencode(dict(view='mine' if base==OP else 'labour',ot=f['day'][0],saved=1))))
                    return send('','303 See Other')
                if f.get('action',[''])[0] in ('issuechange','togglechange','sharehours'):
                    v='projects' if base==PM else 'labour'
                    dest=dict(view=v,customer=1)
                    if 'card' in back and back.get('view',[''])[0] in ('projects','assign','board'):dest=dict(view=back['view'][0],card=back['card'][0])
                    headers.append(('Location','/?'+urlencode(dest)))
                    return send('','303 See Other')
                if 'devicejob' in back and back.get('view',[''])[0] in ('mine','assign'):
                    headers.append(('Location','/?'+urlencode(dict(view=back['view'][0],devicejob=back['devicejob'][0]))))
                    return send('','303 See Other')
                if f.get('action')==['sheetsign']:
                    headers.append(('Location','/?view=sheets&sheet='+str(int(f['id'][0]))));return send('','303 See Other')
                if f.get('action',[''])[0] in ('pattern','cover','clearcover'):
                    headers.append(('Location','/?'+urlencode(dict(view='inspections',week=f['day'][0]))))
                    return send('','303 See Other')
                if f.get('action')==['fivecheck']:
                    headers.append(('Location','/?'+urlencode(dict(view='five',shift=f['shift'][0],dept=parse_qs(env['QUERY_STRING']).get('dept',[''])[0]))))
                    return send('','303 See Other')
                if f.get('action',[''])[0] in ('editcard','docsign'):
                    headers.append(('Location','/?'+urlencode(dict(view='projects',card=f['id'][0]))))
                    return send('','303 See Other')
                view=parse_qs(env['QUERY_STRING']).get('view',[''])[0]
                if view in pages(cfg.base(c,u)) or (view=='setup' and u['role']==ADMIN):
                    headers.append(('Location','/?view='+view));return send('','303 See Other')
                return redirect()
            export=parse_qs(env['QUERY_STRING']).get('export',[''])[0]
            if export in ('panelhoursxlsx','panelhourscsv'):
                check(base in (MGR,SUPV))
                return spreadsheet(panel_hours(c,parse_qs(env['QUERY_STRING']),True),send,headers,export[10:],'Panel-labour')
            if export=='customerxlsx':
                check(base in (PM,SUPV,MGR))
                return spreadsheet(customer.export(sys.modules[__name__],c,u['id'],base),send,headers,'xlsx','Customer-rework')
            if export in ('taskscsv','tasksxlsx'):
                check(base in (MGR,SUPV))
                weekstart,end,data=taskweek(c,parse_qs(env['QUERY_STRING']))
                return spreadsheet(data,send,headers,export[5:],'Tasks-'+str(weekstart))
            if export in ('fivecsv','fivexlsx'):
                check(base in (MGR,SUPV))
                return spreadsheet(stations.data(c,parse_qs(env['QUERY_STRING'])),send,headers,export[4:],'Station-5S')
            if export in ('labourcsv','labourxlsx'):
                check(base in (MGR,SUPV))
                return download112(c,parse_qs(env['QUERY_STRING']),send,headers,export[6:])
            if export:
                check(cfg.base(c,u)==MGR and export in ('board','history'))
                out=io.StringIO()
                writer=csv.writer(out)
                cursor=c.execute('select ts,actor,msg from history order by id desc' if export=='history' else 'select p.project,p.id as panel,p.job,p.serial,p.due,p.start,p.end,p.finished,w.area,w.status,w.notes from panels p join work w on p.id=w.panel order by p.id,w.id')
                writer.writerow([col[0] for col in cursor.description])
                for row in cursor:
                    writer.writerow([("'"+x if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')) else x) for x in row])
                headers.append(('Content-Disposition','attachment; filename=PanelFlow-'+export+'.csv'))
                return send('\ufeff'+out.getvalue(),typ='text/csv; charset=utf-8')
            body=render(c,u,session['csrf'],parse_qs(env['QUERY_STRING']))
            target='/display' if base==OP else '/locked' if GATE else '/'
            attrs=f'<main data-page="{digest(session["csrf"])}" data-left="{session["expires"]-now}" data-target="{target}" data-rev="{revision}">'
            return send(body.replace('<main>',attrs,1))
    except (ValueError,OverflowError,sqlite3.IntegrityError) as err:
        message='Duplicate or invalid record.' if isinstance(err,sqlite3.IntegrityError) else str(err)
        return send(shell('<main><h1>Request declined</h1><p>'+e(message)+'</p><a href="/">Return to workspace</a></main>'),'403 Forbidden')
from contextlib import closing
import tempfile
def validate(c):
    check(one(c,'pragma user_version')[0]==107,'Expected a PanelFlow v107–110 database')
    check(one(c,'pragma integrity_check')[0]=='ok','Integrity check failed')
    check(one(c,"select 1 from users where active and role='Plant Admin'"),'No administrator')
    check(not one(c,'pragma foreign_key_check'),'Broken links')
    for t in 'users work panels projects history cars mail sessions tickets roles departments settings'.split():
        one(c,'select * from '+t+' limit 1')
def snapshot(source,dest,recover=False):
    source=Path(source).absolute()
    dest=Path(dest).absolute()
    check(source.is_file() and not dest.exists(),'Select an existing source and an unused destination.')
    with tempfile.TemporaryDirectory(dir=dest.parent,prefix='.pf-') as d:
        tmp=Path(d)/'snapshot.db'
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as c,closing(sqlite3.connect(tmp)) as b:
            c.backup(b)
            validate(b)
            b.execute('pragma secure_delete=on')
            with b:
                b.execute('delete from sessions')
                b.execute('delete from tickets')
                if recover:
                    schema(b)
                    b.execute("update mail set status='Review delivery' where status in ('Pending','Sending')")
                    audit(b,'System','Restored backup. Check notification history before resuming delivery.')
            validate(b)
        tmp.chmod(0o600)
        os.link(tmp,dest)
def backup(dest):snapshot(DB,dest)
def restore(source):snapshot(source,DB,True)
def drill(source):
    with tempfile.TemporaryDirectory() as root:
        dest=Path(root)/'recovery.db'
        snapshot(source,dest,True)
        with closing(sqlite3.connect(dest)) as c:
            for t in ('sessions','tickets'):check(not one(c,'select 1 from '+t))
            print('Recovery check passed. Temporary copy only.')
            for t in ('users','projects','panels','work','cars','history'):
                print(t,one(c,'select count(*) from '+t)[0])
def directory():
    return Path(os.getenv('PF_BACKUP_DIR',DB.parent/'Backups')).absolute()
def save_copy(kind):
    folder=directory()
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    dest=folder/(kind+'-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.sqlite3')
    backup(dest)
    print('Verified backup',dest,flush=True)
    return dest
backup_status='Waiting for first automatic backup'
def automatic():
    global backup_status
    save_copy('auto')
    files=sorted((p for p in directory().glob('auto-*.sqlite3') if re.fullmatch(r'auto-\d{8}-\d{6}-\d{6}\.sqlite3',p.name) and not p.is_symlink()),key=lambda p:p.stat().st_mtime_ns)
    for old in files[:-48]:old.unlink()
    backup_status='Automatic backup verified · '+datetime.now().strftime('%Y-%m-%d %H:%M')+' server time'
def backup_loop():
    global backup_status
    while True:
        try:automatic()
        except Exception as err:
            backup_status='Automatic backup failed. Check the server log. Retrying in 5 minutes.'
            print(backup_status,err,file=sys.stderr,flush=True)
            time.sleep(300)
        else:time.sleep(3600)
def main():
    if hasattr(os,'umask'):os.umask(0o077)
    cmd=sys.argv[1] if len(sys.argv)>1 else 'run'
    if cmd=='check-backup':return drill(sys.argv[2])
    if cmd=='save-copy':return save_copy('manual')
    if cmd in ('import107','import108','import109'):
        source=Path(sys.argv[2]).absolute()
        check(source.is_file() and not DB.exists(),'Choose the old database and use a fresh v110 folder.')
        with sqlite3.connect(source.as_uri()+'?mode=ro',uri=True) as src:
            check(one(src,'pragma user_version')[0]==107,'Expected v107 through v109')
        restore(source)
        with conn() as c:cfg.migrate(c,OPS,SUP,ROLES);schema(c)
        return
    if cmd=='restore':return restore(sys.argv[2])
    if cmd=='init':return init(sys.argv[2])
    if cmd=='backup':return backup(sys.argv[2])
    if cmd=='upgrade':
        check(DB.is_file(),'Select your v106 database first')
        backup(sys.argv[2])
        with conn() as c:cfg.migrate(c,OPS,SUP,ROLES);schema(c)
        return
    if cmd!='mac':check(DB.is_file(),'Initialize the server first')
    if cmd=='code':return print(ticket(sys.argv[2]))
    if cmd=='mac':
        check(not GATE and MAIL=='preview','Use server mode for IT deployment')
        if not DB.exists():init(input('Choose a fictional administrator ID: ').strip())
        cmd='run'
    check(cmd=='run'  and MAIL in ('preview','smtp'))
    if GATE:check(len(GATE)>=32)
    if MAIL=='smtp':check(GATE and os.environ['PF_URL'].startswith('https://') and email(os.environ['PF_FROM']) and os.environ['PF_SMTP'])
    with conn() as c:check(one(c,'pragma user_version')[0]==107,'Run python3 server.py upgrade NEW-BACKUP.db first.')
    with make_server('127.0.0.1',PORT,app,server_class=PilotHTTP) as server:
        print(f'PanelFlow listening on 127.0.0.1:{PORT}',flush=True)
        if sys.argv[-1]=='mac':
            import webbrowser
            with conn() as c:admin=one(c,"select id from users where active=1 and role='Plant Admin' order by rowid limit 1")[0]
            print('Administrator code (single use, 10 min):',ticket(admin),flush=True)
            webbrowser.open(f'http://127.0.0.1:{PORT}/')
        threading.Thread(target=backup_loop,daemon=True).start()
        threading.Thread(target=worker,daemon=True).start()
        server.serve_forever()
if __name__=='__main__':raise SystemExit('Open Start-Demo.command')
