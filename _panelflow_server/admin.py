"""Persistent plant configuration, shared by all sessions."""
import base64,json,re
STEPS={'departments':('Departments','Review production order and support routing.'),'roles':('Roles','Set the access needed for each job.'),'staff':('Employees','Add the team and verify their roles.'),'branding':('Company logo','Check the header on workstations.'),'mail':('Notifications','Review the sender and message text.'),'links':('Workspace links','Check each link using the intended role.')}
def migrate(c,ops,support,roles):
    c.execute('begin immediate')
    version=c.execute('pragma user_version').fetchone()[0]
    if version==107:return
    if version!=0:raise ValueError('Unsupported database version')
    c.execute('create table departments(id text primary key collate nocase,kind text,position integer,active integer default 1,version integer default 1)')
    c.execute('create table roles(id text primary key collate nocase,base text,report integer,finish integer,active integer default 1,version integer default 1)')
    c.execute('create table settings(id text primary key,value text,version integer default 1)')
    for kind,names in [('Production area',ops),('Support',support),('Directory',['Projects'])]:
        c.executemany('insert into departments(id,kind,position) values(?,?,?)',[(v,kind,i) for i,v in enumerate(names)])
    for r in roles:
        yes=r in ('Operator','Manager','Supervisor')
        c.execute('insert into roles(id,base,report,finish) values(?,?,?,?)',(r,r,yes,yes))
    c.executemany('insert into settings(id,value) values(?,?)',[(k,'0') for k in STEPS]+[('drawings',''),('logo',''),('sender','PanelFlow'),('intro','Open PanelFlow to review this CAR.')])
    c.execute('delete from sessions');c.execute('delete from tickets')
    c.execute('pragma user_version=107')
def value(c,k):return c.execute('select value from settings where id=?',(k,)).fetchone()[0]
def profile(c,u):return c.execute('select * from roles where id=? and active=1',(u['role'],)).fetchone()
def base(c,u):
    p=profile(c,u)
    return p['base'] if p else None
def areas(c,kind):
    return [r[0] for r in c.execute('select id from departments where active and kind=? order by position,id',(kind,))]
def active_roles(c):return [r[0] for r in c.execute('select id from roles where active order by rowid')]
def validname(x):
    if not re.fullmatch(r"[\w][\w .()&/-]{0,54}",x):raise ValueError('Use a short name without special punctuation.')
    return x
def invalidate(c,i):
    for t in ('sessions','tickets'):c.execute('delete from '+t+' where uid=?',(i,))
def can_change(c,i):
    if any(i in json.loads(r[0]) for r in c.execute("select crew from work where status!='Complete'")):raise ValueError('Reassign open work first.')
    if c.execute("select 1 from cars where status!='Closed' and (owner=? or reporter=?)",(i,i)).fetchone():raise ValueError('Close active CARs first.')
    if c.execute('select 1 from projects where ? in (pm,backup,manager,eng)',(i,)).fetchone():raise ValueError('This profile is a project contact. Keep the role and access until projects can be reassigned.')
def manage(c,u,f,a,val,existing,bump,check,email,roles):
    if a=='review':
        r=existing('settings');check(r['id'] in STEPS)
        done='0' if r['value']=='1' else '1'
        bump(c,'settings',r,value=done)
        return STEPS[r['id']][0]+(' reviewed' if done=='1' else ' reopened')
    if a=='newdept':
        kind=val('kind');check(kind in ('Production area','Support'))
        n=validname(val('name'))
        c.execute('insert into departments(id,kind,position) values(?,?,(select count(*) from departments))',(n,kind))
        return 'Added '+kind+' · '+n
    if a=='order':
        r=existing('departments');order=areas(c,'Production area')
        check(r['id'] in order)
        k=order.index(r['id']);j=order.index(val('target')) if val('target',False) else k+int(val('move'))
        check(0<=j<len(order),'Already at the edge')
        order.insert(j,order.pop(k))
        for pos,i in enumerate(order):c.execute('update departments set position=?,version=version+1 where id=?',(pos,i))
        return 'Production order · '+' → '.join(order)
    if a=='deptstate':
        r=existing('departments');n=r['id']
        if r['active']:
            check(not c.execute('select 1 from users where dept=? and active',(n,)).fetchone(),'Move active employees first.')
            check(not c.execute("select 1 from cars where dept=? and status!='Closed'",(n,)).fetchone(),'Close open CARs first.')
            check(not c.execute("select 1 from work where area=? and status!='Complete' and not (area='Rework' and status='Waiting')",(n,)).fetchone(),'Complete existing panel steps first.')
            check(not any(n in json.loads(x[0]) for x in c.execute('select route from projects')),'An existing project still requires this operation.')
        bump(c,'departments',r,active=1-r['active'])
        return ('Retired ' if r['active'] else 'Restored ')+n
    if a in ('newrole','permissions','rolestate'):
        if a=='rolestate':
            r=existing('roles');check(r['id']!=roles[0])
            check(not c.execute('select 1 from users where role=?',(r['id'],)).fetchone(),'Reassign all profiles first.')
            bump(c,'roles',r,active=1-r['active'])
            return ('Retired ' if r['active'] else 'Restored ')+r['id']
        b=val('base');check(b in roles[1:])
        allowed=b in ('Operator','Supervisor','Manager')
        flags=dict(base=b,report=int(allowed and 'report' in f),finish=int(allowed and 'finish' in f))
        if a=='newrole':
            n=validname(val('name'))
            c.execute('insert into roles(id,base,report,finish) values(?,?,?,?)',(n,*flags.values()))
        else:
            r=existing('roles');n=r['id'];check(n!=roles[0] and r['active'])
            members=list(c.execute('select id from users where role=?',(n,)))
            check(n not in roles or n==b,'Built-in role types are fixed.')
            check(not members or b==r['base'],'Reassign profiles before changing role type.')
            bump(c,'roles',r,**flags)
            for x in members:invalidate(c,x[0])
        return n+' permissions · '+json.dumps(flags)
    if a=='employee':
        r=existing('users');role=val('role');dept=val('dept')
        check(role in active_roles(c) and c.execute('select 1 from departments where id=? and active',(dept,)).fetchone())
        if role!=r['role'] or dept!=r['dept']:
            check(r['id']!=u['id'],'You cannot change your own access.')
            can_change(c,r['id'])
        bump(c,'users',r,name=val('name'),role=role,dept=dept,email=email(val('email',False)))
        if r['id']!=u['id']:invalidate(c,r['id'])
        return 'Updated '+r['id']+' · '+role+' · '+dept
    if a=='sender':
        r=existing('settings');check(r['id']=='sender')
        n=validname(val('sender'));bump(c,'settings',r,value=n)
        c.execute("update settings set value=?,version=version+1 where id='intro'",(val('intro'),))
        return 'Notification settings updated · '+n
    if a in ('logo','resetlogo'):
        r=existing('settings');check(r['id']=='logo')
        s=''
        if a=='logo':
            s=f.get('image',[''])[0]
            check(s.startswith('data:image/png;base64,') and len(s)<355000,'Select an image under 256 KB.')
            buf=base64.b64decode(s.split(',',1)[1],validate=True)
            check(buf.startswith(b'\x89PNG\r\n\x1a\n') and len(buf)<=262144,'Invalid PNG')
        bump(c,'settings',r,value=s)
        return 'Updated company logo'
    raise ValueError('Unknown action')
