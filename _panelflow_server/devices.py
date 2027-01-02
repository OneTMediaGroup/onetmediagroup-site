import json,re,time
from html import escape as e
def setup(c):
    c.execute("create table handoffs(id integer primary key, device integer references devices(id), previous text, actor text, stamp integer, note text)")
    c.execute("create table devices(id integer primary key,work integer references work(id),tag text collate nocase,location text default '',owner text references users(id),done integer,version integer default 1,unique(work,tag))")
def reserved(c,w,uid,ref):
    return c.execute("select 1 from devices where work=? and owner=? and done is null and 'Device '||tag=?",(w,uid,ref)).fetchone()
def running(r,d):
    return r and r['work']==d['work'] and r['kind']=='Production' and r['ref']=='Device '+d['tag']
def change(s,c,uid,role,a,val,num,existing):
    manage=role in (s.SUPV,s.MGR)
    d=existing('devices');w=s.get(c,'work',d['work'])
    s.check(w['area']=='Pre-wiring' and not d['done'] and w['status'] in ('Assigned','In progress'),'Refresh the device list.')
    s.check((role==s.OP and uid in json.loads(w['crew'])) or (manage and a=='releaseunit'))
    r=s.current(c,uid)
    s.check(num('prior')==(r['id'] if r else 0),'Activity changed. Refresh the device list.')
    label=w['panel']+' · '+w['area']+' · '+d['tag']
    if a=='takeunit':
        s.check(d['owner'] in (None,uid),'Already reserved. Refresh the device list.')
        s.check(not running(r,d),'Already timing this device.')
        s.bump(c,'devices',d,owner=uid)
        s.clock(c,uid,lambda k,*args:{'kind':'Production','ref':'Device '+d['tag']}[k],num,lambda t:w)
        detail='Continued WIP' if not d['owner'] and s.one(c,'select 1 from handoffs where device=?',d['id']) else 'Started'
    elif a=='finishunit':
        s.check(d['owner']==uid and running(r,d),'Resume your device before finishing it.')
        s.bump(c,'devices',d,done=int(time.time()))
        c.execute('update labour set ended=? where id=?',(int(time.time()),r['id']))
        detail='Completed'
    else:
        s.check(d['owner'] and (manage or d['owner']==uid))
        note=val('reason')
        now=int(time.time())
        if running(s.current(c,d['owner']),d):
            s.check(d['owner']==uid,'The operator must stop their timer first.')
            s.check(now>=r['began'],'Check server time')
            c.execute('update labour set ended=? where id=?',(now,r['id']))
        c.execute('insert into handoffs(device,previous,actor,stamp,note) values(?,?,?,?,?)',(d['id'],d['owner'],uid,now,note))
        detail='WIP · '+s.get(c,'users',d['owner'])['name']+' · '+note
        s.bump(c,'devices',d,owner=None)
    s.audit(c,uid,label+' · '+detail)
def screen(s,c,uid,role,v,q,form,name):
    w=s.get(c,'work',q['devicejob'][0])
    manage=role in (s.MGR,s.SUPV)
    s.check(w['area']=='Pre-wiring' and (manage or role==s.OP and uid in json.loads(w['crew'])))
    out=f'<a href="/?view={v}">← Back to list</a><h2>{e(w["panel"])} · {e(w["area"])}</h2>'
    if not manage:out+=s.clockscreen(c,uid,form,name)
    r=s.current(c,uid);prior=s.field('prior','','hidden',r['id'] if r else 0)
    rows=[];total=0
    for d in c.execute('select * from devices where work=? order by tag',(w['id'],)):
        owner=d['owner'];act=''
        history=[]
        for h in c.execute('select * from handoffs where device=? order by id desc',(d['id'],)):
            by=name(h['previous'])+(' · recorded by '+name(h['actor']) if h['actor']!=h['previous'] else '')
            history.append('<p><small>'+by+time.strftime(' · %b %d, %Y %H:%M',time.localtime(h['stamp']))+'</small><br>'+e(h['note'])+'</p>')
        notes='—'
        if history:
            notes=s.fold('Handoff history',''.join(history)) if d['done'] else history[0]+(s.fold('Earlier notes',''.join(history[1:])) if len(history)>1 else '')

        live=owner and running(s.current(c,owner),d)
        if d['done']:state='Complete';total+=1
        else:
            state='In progress' if live else 'Reserved' if owner else 'WIP' if history else 'Available'
            if not manage and not owner:act=form('takeunit','Continue WIP' if history else 'Start',prior,d)
            if owner==uid and not manage:
                act=form('finishunit','Finish device',prior,d) if live else form('takeunit','Resume',prior,d)
            if owner and (owner==uid or (manage and not live)):
                act+=s.fold('Leave as WIP',form('releaseunit','Stop & hand off' if live else 'Save handoff',prior+s.field('reason','Where did you stop? What’s next?'),d))
        rows.append((e(d['tag'])+('<br><small>'+e(d['location'])+'</small>' if d['location'] else ''),s.badge(state) if state!='WIP' else '<strong class="wip">WIP</strong>',name(owner),notes,act))
    out+=f'<h3>Devices · {total} of {len(rows)} complete</h3><p>Breaks and stopping time keep your device reserved. Choose Leave as WIP to hand off unfinished work. Follow the station cone and WIP label procedure.</p>'
    return out+s.table('Device|Status|Operator|Handoff|Action',rows)

def operation(route):
    return 'Pre-wiring' if 'Pre-wiring' in route else None

def parse_tags(text,confirmed=False):
    rows=text.strip().splitlines()
    if rows and rows[0].strip().lower() in ('device','device tag','device id','device name','tag'):rows.pop(0)
    result=[];seen=set();repeat=False
    for row in rows:
        for cell in row.split(','):
            t=cell.strip()
            if not t:continue
            m=re.fullmatch(r'(.+?)(?: +[xX] *| *[×*] *)([0-9]{1,4})',t)
            tag=(m[1] if m else t).strip()
            qty=int(m[2]) if m else 1
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._:/()-]{0,49}',tag) or not qty or len(result)+qty>1000:
                raise ValueError('Check device names and quantities. Maximum 1,000 devices per panel.')
            tag=' '.join(tag.upper().split())
            if tag in seen:repeat=True
            seen.add(tag);result.extend([tag]*qty)
    if text.strip() and not result:raise ValueError('Enter at least one device.')
    if repeat and not confirmed:raise ValueError('Confirm repeated devices or combine them with a quantity, such as Switch x 3.')
    from collections import Counter
    totals=Counter(result);counts=Counter();labels=[]
    for tag in result:
        counts[tag]+=1
        labels.append(tag+' '+str(counts[tag]) if totals[tag]>1 else tag)
    if len(set(labels))!=len(labels):raise ValueError('A numbered device conflicts with an existing name. Use distinct labels.')
    return labels

def entry(area):
    return f"""<fieldset class="tagimport"><legend>Devices · {e(area)}</legend>
    <label>Device tags or names<textarea required name="tags" rows="4" maxlength="50000" placeholder="Switch x 3, Relay x 2, Z1R"></textarea></label>
    <p>Paste one Excel column or separate devices with commas. Use Switch × 3 for three switches. Numbers identify copies in PanelFlow. Check positions against the drawing.</p>
    <p class="tagcount" aria-live="polite"></p>
    <p class="repeatwarn" hidden><label><input type="checkbox" name="repeatok" value="yes">Keep repeated entries as separate devices</label></p>
    <div class="locations"></div><input type="hidden" name="positions">
    <label><input type="checkbox" name="untagged">No device tracking for this panel</label></fieldset>"""
