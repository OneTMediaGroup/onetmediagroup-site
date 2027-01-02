import json, inspection
from datetime import date,datetime
from html import escape as e
items={'Mounting':"""Model matches BOM and item description
Panel-to-pallet straps
Pallet silkscreen and cosmetics
Panel-to-pallet mounting bolts
Cabinet top hooks per drawing
Panel finish and door alignment
Interconnect side gasket
Hardware kit, keys and ground nuts
Wire duct condition before and after installation
Blank plate finish and edges
Blank plate cutouts per drawing
Mounted device type, model and quantity
Device orientation and location
Mounting screw tightening per approved specification
Device screw tightening per approved specification
Label information, barcode and legibility
Label orientation and location
Transducer requirement verified
Transducer programming verified
Keys attached inside door""".splitlines(),
'Panel wiring':"""Mounting and pre-wiring records and matching device reports
Panel and blank plate finish, panel keys
Labelling, crimping, harnessing and terminations
Ground bar spare screws present
Ground bar spare screw tightness per approved specification
Screw tightness per approved specification
Star washer location and metal contact per drawing
Device caps
Panel cleaned before handoff""".splitlines()}
def setup(c):
    c.execute('create table sheetlog(id integer primary key, work integer references work(id),actor text,stamp text,data text)')
def records(c,i):
    return [dict(json.loads(r['data']),seq=r['id'],uid=r['actor'],stamp=r['stamp']) for r in c.execute('select * from sheetlog where work=? order by id',(i,))]
def stage(log):
    if not log:return 'Assembly'
    x=log[-1]
    if 'Reject' in x['answers']:return 'Rework'
    return {'Assembly':'Inspection','Rework':'Reinspection'}.get(x['step'],'Accepted')
def eligible(c,uid):
    g=c.execute("select id from duties where active=1 and label='Panel inspection'").fetchone()
    p=g and inspection.pattern(c,g[0],date.today())
    return bool(p and uid in json.loads(p['qualified']))
def allowed(c,w,log,uid):
    step=stage(log)
    if step in ('Assembly','Rework'):return uid in json.loads(w['crew'])
    return step!='Accepted' and eligible(c,uid) and uid not in {x['uid'] for x in log if x['step'] in ('Assembly','Rework')}
def metadata(s,c,w):
    p=s.get(c,'panels',w['panel'])
    r=c.execute('select data from jobcards where id=?',(p['id'],)).fetchone()
    d=json.loads(r[0]) if r else {}
    return ' · '.join([p['project'],p['job'],'Serial '+(p['serial'] or '—')]+[k+' '+(d.get(k) or '—') for k in ('catalog','revision','sales','po')])
def save(s,c,u,val,num,existing):
    w=existing('work');i=w['id'];area=w['area'];uid=u['id']
    log=records(c,i);step=stage(log)
    s.check(area in items and w['status']!='Waiting' and s.cfg.base(c,u)==s.OP and allowed(c,w,log,uid))
    s.check(num('seq')==(log[-1]['seq'] if log else 0) and val('step')==step and val('meta')==metadata(s,c,w),'Checklist or job changed. Refresh before signing.')
    a=[val('a'+str(j)) for j in range(len(items[area]))]
    notes=[val('n'+str(j),False) for j in range(len(a))]
    s.check(all(x in ('Accept','Reject','N/A') and (x!='Reject' or n) for x,n in zip(a,notes)),'Comment on each rejected item.')
    extra={}
    if area=='Mounting':extra['Supplier']=val('supplier')
    else:
        for j in [4,5]:
            if a[j]!='N/A':extra['Item '+str(j+1)+' · Tool / calibration due']=val('tool'+str(j))+' / '+date.fromisoformat(val('due'+str(j))).isoformat()
    s.check(val('signer',False)==uid,'SSO does not match the signed-in operator. Check your SSO and try again.')
    data=dict(step=step,answers=a,notes=notes,extra=extra,actor=u['name'],meta=metadata(s,c,w),questions=items[area])
    c.execute('insert into sheetlog(work,actor,stamp,data) values(?,?,?,?)',(i,uid,datetime.now().isoformat(' ',timespec='seconds'),json.dumps(data)))
    s.audit(c,uid,w['panel']+' · '+area+' · '+step+' signed · '+stage(log+[data]))
def screen(s,c,q,form,uid,role):
    op=role==s.OP
    if 'sheet' not in q:
        rows=[]
        for w in c.execute("select * from work where area in ('Mounting','Panel wiring') and status!='Waiting' order by panel, id"):
            log=records(c,w['id'])
            if op and uid not in json.loads(w['crew']) and not any(x['uid']==uid for x in log) and not (log and eligible(c,uid)):continue
            if not log and not json.loads(w['crew']):continue
            rows.append((e(w['panel']),e(w['area']),s.badge(stage(log)),e(log[-1]['actor']) if log else '—',f'<a href="/?view=sheets&sheet={w["id"]}">Open checklist</a>'))
        return '<p>Open a panel to review signed records or complete your step.</p>'+s.table('Panel|Operation|Checklist stage|Last signed by|Record',rows)
    w=s.get(c,'work',q['sheet'][0]);area=w['area'];i=w['id'];log=records(c,i);step=stage(log)
    s.check(area in items and w['status']!='Waiting' and (not op or uid in json.loads(w['crew']) or any(x['uid']==uid for x in log) or (log and eligible(c,uid))))
    meta=metadata(s,c,w)
    out='<article class="sheet"><a href="/?view=sheets">← All checklists</a><h2>'+e(w['panel']+' · '+area)+'</h2><p>'+e(meta)+'</p>'+s.badge(step)+'<p>Draft template · Use approved plant procedures and records for release.</p>'
    if log:out+='<p class="printhelp">Use Print in your browser to save the signed history as PDF.</p>'
    for x in reversed(log):
        rows=[(str(j+1),e(t),s.badge(a) if a!='Reject' else '<strong class="missing">Reject</strong>',e(n)) for j,(t,a,n) in enumerate(zip(x['questions'],x['answers'],x['notes']))]
        out+='<section class="signed"><h3>'+e(x['step']+' · '+x['actor']+' · '+x['stamp'])+'</h3><div>'+e(x['meta'])+'</div><div>'+e(' · '.join(k+' '+v for k,v in x['extra'].items()))+'</div>'+s.table('#|Check|Result|Comment',rows)+'</section>'
    if op and allowed(c,w,log,uid):
        out=out.replace("<article class=\"sheet\">","<article class=\"sheet\"><a href=\"#sign\">Go to "+step.lower()+" ↓</a> · ",1) if log else out
        body=s.field('seq','','hidden',log[-1]['seq'] if log else 0)+s.field('step','','hidden',step)+s.field('meta','','hidden',meta)
        if area=='Mounting':body+=s.field('supplier','Supplier','text',log[-1]['extra']['Supplier'] if log else '')
        rows=[]
        for j,t in enumerate(items[area]):
            more=''
            if area=='Panel wiring' and j in (4,5):more=s.field('tool'+str(j),'Tool asset','text','','')+s.field('due'+str(j),'Calibration due','date','','')
            opts=''.join(f'<label><input required type=radio name=a{j} value="{v}">{v}</label>' for v in ('Accept','Reject','N/A'))
            rows.append((str(j+1),e(t)+more,'<div class=results>'+opts+'</div>',f'<input name=n{j} aria-label="Item {j+1} comment" maxlength=500>'))
        body+=s.table('#|Check|Result|Comment if rejected',rows)+f'<label>Confirm SSO · {e(s.get(c,"users",uid)["name"])}<input type=password name=signer required autocomplete=off placeholder="Scan or enter SSO"></label><strong class=missing role=alert></strong>'
        out+='<div class="entry" id="sign"><h3>'+step+'</h3>'+form('sheetsign','Sign '+step.lower(),body,w)+'</div>'
    elif step in ('Inspection','Reinspection'):out+='<p>Waiting for a different eligible Panel inspection operator.</p>'
    return out+'</article>'
