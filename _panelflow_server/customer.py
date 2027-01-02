from html import escape as e
import time
def setup(c):
    c.execute("""create table customer(id integer primary key,panel text references panels(id),po text collate nocase,scope text collate nocase,issuer text,issued integer,closed int default 0,version int default 1,unique(panel,po,scope))""")
    c.execute("create table summaries(id integer primary key,request integer references customer(id),created integer,actor text,recipient text,body text)")
def label(x):
    return f"CR-{x['id']} · {x['po']}"
def details(c,i):
    return list(c.execute("""select l.*,u.name,w.area from labour l join users u on l.uid=u.id join work w on l.work=w.id where l.customer=? and l.kind='Customer rework' order by l.began,l.id""",(i,)))
def total(rows):
    return sum(r['ended']-r['began'] for r in rows if r['ended'] is not None)
def visible(s,c,uid,role,pid=None):
    for x in c.execute('select * from customer order by closed,id desc'):
        if pid and x['panel']!=pid:continue
        p=s.get(c,'panels',x['panel']);g=s.get(c,'projects',p['project'])
        if role in (s.SUPV,s.MGR) or (role==s.PM and uid in (g['pm'],g['backup'])):
            yield x,p,g,details(c,x['id'])
def change(s,c,uid,role,a,val,existing):
    if a=='issuechange':
        p=existing('panels');g=s.get(c,'projects',p['project'])
        s.check(not p['finished'] and role==s.PM and uid in (g['pm'],g['backup']))
        po=' '.join(val('customerpo').split());scope=val('scope')
        s.check(len(po)<=80 and len(scope)<=500,'Check PO and requested change.')
        i=c.execute('insert into customer(panel,po,scope,issuer,issued) values(?,?,?,?,?)',(p['id'],po,scope,uid,int(time.time()))).lastrowid
        return s.audit(c,uid,f"{p['id']} · Issued CR-{i} · {po} · {scope}")
    x=existing('customer');p=s.get(c,'panels',x['panel']);g=s.get(c,'projects',p['project'])
    rows=details(c,x['id'])
    s.check(all(r['ended'] is not None for r in rows),'Stop active customer rework timers first.')
    if a=='togglechange':
        s.check(role==s.PM and uid in (g['pm'],g['backup']) and (not x['closed'] or not p['finished']))
        s.bump(c,'customer',x,closed=1-x['closed'])
        action='Reopened' if x['closed'] else 'Closed'
    else:
        s.check(role in (s.SUPV,s.MGR) and rows)
        pm=s.get(c,'users',g['pm'])
        body=message(s,x,p,g,rows)
        s.check(val('snapshot')==s.digest(body),'Hours changed. Refresh before reporting.')
        last=s.one(c,'select * from summaries where request=? order by id desc limit 1',x['id'])
        s.check(not last or last['body']!=body,'Already reported.')
        c.execute('insert into summaries(request,created,actor,recipient,body) values(?,?,?,?,?)',(x['id'],int(time.time()),uid,pm['id'],body))
        state=('Pending' if s.MAIL=='smtp' else 'Preview') if pm['active'] and pm['email'] else 'No contact'
        c.execute('insert into mail(car,event,recipient,body,status) values(NULL,?,?,?,?)',('Customer rework CR-'+str(x['id']),pm['email'] or 'No contact',body,state))
        action='Shared hours with '+pm['name']
    s.audit(c,uid,action+' · '+label(x)+' · '+p['id'])
def message(s,x,p,g,rows):
    return f"{g['name']} · {p['id']} · {p['job']}\n{label(x)}\n{x['scope']}\nTotal labour (h:mm:ss): {s.duration112(total(rows))}\n"+'\n'.join(f"{s.stamp112(r['began'])} – {s.stamp112(r['ended'])} · {r['area']} · {s.duration112(r['ended']-r['began'])}" for r in rows if r['ended'] is not None)
def operator(s,c,w,prior,form):
    out=''
    for x in c.execute('select * from customer where panel=? and closed=0',(w['panel'],)):
        out+='<p><b>'+e(label(x))+'</b><br>'+e(x['scope'])+'</p>'+form('clock','Start customer rework',prior+s.field('kind','','hidden','Customer rework')+s.field('request','','hidden',x['id']),w)
    return s.fold('Customer rework',out) if out else ''
def report(s,c,uid,role,form,panel=None):
    out='';lines=[]
    if panel is not None and role==s.PM and not panel['finished']:
        out=s.fold('New customer request',form('issuechange','Issue request',s.field('customerpo','Customer PO','text','','required maxlength=80')+s.field('scope','Requested change','text','','required maxlength=500'),panel))
    for x,p,g,rows in visible(s,c,uid,role,panel['id'] if panel else None):
        running=sum(r['ended'] is None for r in rows)
        body=message(s,x,p,g,rows)
        logs=list(c.execute('select * from summaries where request=? order by id desc',(x['id'],)))
        state='Closed' if x['closed'] else 'Open'
        info='<p>'+e(x['scope'])+'</p><p>Issued by '+e(s.get(c,'users',x['issuer'])['name'])+' · '+s.stamp112(x['issued'])+'</p>'
        if rows:info+=s.table('Operation|Start|Stop|Labour',[(e(r['area']),s.stamp112(r['began']),s.stamp112(r['ended']) or 'Running',s.duration112(r['ended']-r['began']) if r['ended'] is not None else '—') for r in rows])
        if logs:
            for h in logs:
                info+=s.fold('PM report · '+s.stamp112(h['created'])+' · '+s.get(c,'users',h['recipient'])['name'],'<p>'+e(h['body']).replace('\n','<br>')+'</p>')
        changed=not logs or body!=logs[0]['body']
        status='Updated hours' if changed and logs else 'Shared' if logs else 'Not reported'
        if not running:
            if role==s.PM and (not x['closed'] or not p['finished']):
                info+=form('togglechange','Reopen request' if x['closed'] else 'Close request','',x)
            if rows and changed and role in (s.SUPV,s.MGR):
                info+='<p>To '+e(s.get(c,'users',g['pm'])['name'])+(' · Email preview only</p>' if s.MAIL!='smtp' else ' · Email notification</p>')+form('sharehours','Share report with PM',s.field('snapshot','','hidden',s.digest(body)),x)
        lines.append((e(g['name'])+' · '+e(p['id']),e(label(x))+'<br>'+e(x['scope']),s.badge(state),s.duration112(total(rows))+(f' · {running} running' if running else ''),status,s.fold('Details',info)))
    if lines:out+=s.table('Project / panel|Request / PO|Status|Recorded labour|PM report|',lines)
    return out or '<p>No customer requests.</p>'
def export(s,c,uid,role):
    data=[['Project','Panel','Job','Request','PO','Change','Status','Recorded seconds','Labour hours','Running timers']]
    for x,p,g,rows in visible(s,c,uid,role):
        data.append([g['name'],p['id'],p['job'],x['id'],x['po'],x['scope'],'Closed' if x['closed'] else 'Open',total(rows),round(total(rows)/3600,6),sum(r['ended'] is None for r in rows)])
    return data
