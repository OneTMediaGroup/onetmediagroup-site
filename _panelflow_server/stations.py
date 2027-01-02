ITEMS=['Only current approved panel drawings and traveler present', 'Obsolete documents removed', 'Excess materials and parts removed', 'Scrap and rework clearly identified', 'Tools returned to designated locations', 'Batteries returned to charging stations', 'No missing or broken tools', 'Empty containers returned and old labels removed', 'Empty wire spools moved to the designated area', 'Torque and crimp tools returned to storage cage', 'Excess materials returned to assigned storage', 'Bench surface clean', 'Wire clippings removed', 'Floor area clean and safe', 'Workbench matches standard layout', 'Checklist completed by me', 'No issues deferred to next shift']
import json,time,re
from datetime import date,datetime
from urllib.parse import urlencode
from html import escape as esc
SHIFTS=('Day','Afternoon')
PHASES=('Opening','Closing')
def setup(c):
    c.execute('create table stations(id integer primary key,dept text,label text collate nocase,active integer default 1,version integer default 1,unique(dept,label))')
    c.execute('create table checks(id integer primary key,station integer references stations(id),day text,shift text,phase text,person text references users(id),signed text,ts integer,items text,comment text,unique(station,day,shift,phase))')
def questions(phase):
    if phase=='Closing':return ITEMS
    return ITEMS[:5]+['Tools ready in designated locations','Batteries available for this shift']+ITEMS[7:10]+['Torque and crimp tools accounted for']+ITEMS[11:16]+['No outstanding issues from the previous shift']
def save(c,st,day,shift,phase,uid,name,answers,comment,ts):
    c.execute('insert into checks(station,day,shift,phase,person,signed,ts,items,comment) values(?,?,?,?,?,?,?,?,?)',(st,day,shift,phase,uid,name,ts,json.dumps(list(zip(questions(phase),answers))),comment))
def change(s,c,u,a,val,num,existing):
    role=s.cfg.base(c,u)
    if a=='fivecheck':
        s.check(role==s.OP)
        st=existing('stations')
        day,shift,phase=map(val,('day','shift','phase'))
        s.check(st['active'] and st['dept'] in s.cfg.areas(c,'Production area') and day==date.today().isoformat() and shift in SHIFTS and phase in PHASES,'Review the station, date and shift.')
        answers=[val('r'+str(i)) for i in range(len(ITEMS))]
        s.check(all(x in ('Pass','Fail') for x in answers),'Choose Pass or Fail for every item.')
        s.check(not s.one(c,'select 1 from checks where station=? and day=? and shift=? and phase=?',st['id'],day,shift,phase),'Already recorded for this station and shift. Refresh to view.')
        save(c,st['id'],day,shift,phase,u['id'],u['name'],answers,val('comment',False),int(time.time()))
        msg=shift+' · '+phase+' · '+str(answers.count('Fail'))+' failed'
    else:
        s.check(role==s.ADMIN)
        if a=='addstation':
            dept,label=val('department'),val('label')
            s.check(dept in s.cfg.areas(c,'Production area') and len(label)<=60,'Choose a production area and a short station name.')
            c.execute('insert into stations(dept,label) values(?,?)',(dept,label))
            st=dict(dept=dept,label=label);msg='Added'
        else:
            st=existing('stations')
            s.check(st['active'] or st['dept'] in s.cfg.areas(c,'Production area'),'Restore department first.')
            s.bump(c,'stations',st,active=1-st['active']);msg='Retired' if st['active'] else 'Restored'
    s.audit(c,u['id'],'5S · '+st['dept']+' · '+st['label']+' · '+msg)
def opt(k,label,vals,selected):
    return '<label>'+label+'<select name="'+k+'">'+''.join('<option value="'+esc(x)+'" '+('selected' if x==selected else '')+'>'+esc(x or 'All departments')+'</option>' for x in vals)+'</select></label>'
def report(c,q):
    month=q.get('month',[date.today().isoformat()[:7]])[0]
    date.fromisoformat(month+'-01')
    dept=q.get('dept',[''])[0]
    return month,dept,list(c.execute("""select k.*,s.dept,s.label from checks k join stations s on s.id=k.station where substr(day,1,7)=? and (?='' or s.dept=?) order by day desc,s.dept,s.label,ts desc""",(month,dept,dept)))
def data(c,q):
    _,_,rows=report(c,q)
    result=[['Date','Department','Station','Shift','Check','Employee','Server time','Item','Result','Comment']]
    for r in rows:
        for question,answer in json.loads(r['items']):
            result.append([r[k] for k in ('day','dept','label','shift','phase','signed')]+[datetime.fromtimestamp(r['ts']).isoformat(' '),question,answer,r['comment']])
    return result
def screen(s,c,q,role,form):
    areas=s.cfg.areas(c,'Production area')
    stations=list(c.execute('select * from stations order by dept,label'))
    if role==s.ADMIN:
        return form('addstation','Add station',s.choices('department',areas,'Department')+s.field('label','Workbench / cell'))+s.table('Department|Station|Status|Manage',[(esc(x['dept']),esc(x['label']),'Active' if x['active'] else 'Retired',form('togglestation','Retire' if x['active'] else 'Restore','',x)) for x in stations])
    today=date.today().isoformat()
    shift=q.get('shift',['Day'])[0]
    s.check(shift in SHIFTS)
    month,dept,records=report(c,q)
    manager=role in (s.MGR,s.SUPV)
    def detail(r):
        items=json.loads(r['items'])
        bad=[x for x,y in items if y=='Fail']
        return '<details><summary>'+flag(r)+' · '+esc(r['signed'])+' · '+datetime.fromtimestamp(r['ts']).strftime('%H:%M')+'</summary><p>'+esc(r['comment'])+'</p>'+s.table('Item|Result',[(esc(x),'<strong class="missing">Fail</strong>' if y=='Fail' else 'Pass') for x,y in items])+'</details>'
    def flag(r):
        if not r:return 'Pending'
        n=sum(y=='Fail' for _,y in json.loads(r['items']))
        return '<strong class="missing">'+str(n)+' failed</strong>' if n else '<b class="clear">Pass</b>'
    if manager and 'month' in q:
        out='<a href="/?view=five">← Today</a><form method=get class="filters112"><input type=hidden name=view value=five>'+s.field('month','Month','month',month)+opt('dept','Department',['']+sorted(set(areas+[x['dept'] for x in stations])),dept)+'<button>Show month</button></form>'
        out+='<section><b>'+str(len(records))+' checks submitted · '+str(sum(any(y=='Fail' for _,y in json.loads(r['items'])) for r in records))+' with failed items</b>'+''.join('<a href="/?'+esc(urlencode(dict(export='five'+fmt,month=month,dept=dept)))+'">Export '+fmt.upper()+'</a>' for fmt in ('csv','xlsx'))+'</section>'
        return out+s.table('Day|Department|Station|Shift|Check|Details',[(r['day'],esc(r['dept']),esc(r['label']),r['shift'],r['phase'],detail(r)) for r in records])
    if month!=today[:7]:return '<a href="/?view=five">Today</a>'
    out='<form method=get class="filters112"><input type=hidden name=view value=five>'+opt('dept','Department',['']+areas,dept)+opt('shift','Shift',SHIFTS,shift)+'<button>Show stations</button><b>'+today+'</b></form>'
    if manager:out+='<p><a href="/?view=five&month='+month+'">Monthly report &amp; exports</a> · Pending means no check recorded. A station may be unused.</p>'
    else:out+='<p>Open your station and choose the check you are performing. One submission per station, shift and check.</p>'
    lookup={(r['station'],r['phase']):r for r in records if r['day']==today and r['shift']==shift}
    out+='<div class="day112"><div class="dayrow"><span>Station</span><span>Department</span><span>Opening</span><span>Closing</span></div>'
    count=0
    for st in stations:
        if not st['active'] or st['dept'] not in areas or dept and dept!=st['dept']:continue
        count+=1
        pair=[lookup.get((st['id'],p)) for p in PHASES]
        out+='<details><summary class="dayrow"><span>▸ '+esc(st['label'])+'</span><span>'+esc(st['dept'])+'</span>'+''.join('<span>'+flag(r)+'</span>' for r in pair)+'</summary><div class="checks113">'
        for phase,r in zip(PHASES,pair):
            if r:out+='<h2>'+phase+'</h2>'+detail(r)
            elif not manager:
                body=''.join(s.field(k,'','hidden',v) for k,v in [('day',today),('shift',shift),('phase',phase)])
                body+='<div class="items113"><b>'+esc(st['label'])+' · '+shift+' · '+phase+'</b>'
                for i,item in enumerate(questions(phase)):
                    if i in (0,4,11,14,15):body+='<h3>'+{0:'Sort',4:'Set in order',11:'Shine',14:'Standardize',15:'Sustain'}[i]+'</h3>'
                    body+='<div role=group aria-label="'+esc(item)+'"><span>'+esc(item)+'</span>'+''.join(f'<label><input type=radio required name=r{i} value={v}>{v}</label>' for v in ('Pass','Fail'))+'</div>'
                body+='</div><label>Comment (optional)<textarea name=comment maxlength=1000></textarea></label>'
                out+=s.fold('Start '+phase.lower()+' check',form('fivecheck','Submit '+phase.lower()+' check',body,st))
            else:out+='<p>'+phase+' · Pending</p>'
        out+='</div></details>'
    return out+'</div>'+('' if count else '<p>No active stations in this area.</p>')
