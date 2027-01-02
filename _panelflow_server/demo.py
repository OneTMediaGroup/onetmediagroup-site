import server as s
import os, tempfile, threading, webbrowser
from datetime import date,timedelta
from pathlib import Path
from contextlib import closing
ROOT=Path(__file__).resolve().parent
s.GATE='';s.MAIL='preview';s.PORT=8802
s.DB=Path(os.getenv('PF_DEMO_DATA_DIR',str(ROOT)))/'fictional-demo.sqlite3'
def seed():
    final=s.DB
    if final.exists():
        with closing(s.conn()) as c:
            s.check(c.execute('select value from demo_marker').fetchone()[0]=='demo145','Wrong demo file')
        return
    with tempfile.TemporaryDirectory(dir=final.parent) as temp:
        try:
            s.DB=Path(temp)/'seed.db'
            s.init('9004')
            with closing(s.conn()) as c, c:
                c.execute('create table demo_marker(value text)')
                c.execute("insert into demo_marker values('demo145')")
                def do(uid,action,**fields):
                    f={k:[str(y) for y in (x if isinstance(x,list) else [x])] for k,x in fields.items()}
                    f['action']=[action]
                    s.act(c,s.get(c,'users',str(uid)),f)
                for uid,name,role,dept in [
                    (9001,'Morgan Chen',s.PM,'Projects'),(9002,'Jamie Patel',s.PM,'Projects'),
                    (9003,'Alex Morgan',s.MGR,'Projects'),(2010,'Sam Rivera',s.SUPV,'Projects'),
                    (1001,'Avery Wells',s.OP,'Pre-wiring'),(1002,'Jordan Ellis',s.OP,'Panel wiring'),(1003,'Casey Park',s.OP,'Panel wiring'),
                    (2001,'Riley Brooks','Engineer','Engineering'),(2002,'Taylor Reed','Quality Representative','Quality')]:
                    do(9004,'staff',First=name.split()[0],Last=name.split()[1],SSO=uid,Department=dept,Role=role,Email=f'test{uid}@example.test')
                for emp in ('1001','1003'):s.attendance.setge(c,emp,True)
                day=lambda delta:(date.today()+timedelta(days=delta)).isoformat()
                for i in range(12):
                    g=['Aurora','Orbit','Beacon'][i//4]
                    pm=9002 if i>=8 else 9001
                    route=['Mounting','Wire making','Pre-wiring','Panel wiring','ITP','QA','Packing']
                    if i%4==0:do(pm,'project',project=g,name=g,backup=18003-pm,manager=9003,eng=2001,route=route)
                    fat=i in (1,4,7,10)
                    pid='SIM-'+str(1101+i)
                    do(pm,'panel',id=g,version=1,panel=pid,job=f'JOB-{1101+i}',serial=f'SN-{800+i}',doors=i%3+1,wires=350+120*i,devices=8+2*i,tags="Z1R,Z2R" if i==0 else "Z1R,Z2R,Z3R,X1R,X2R,Switch x 3" if i==5 else "",positions='{"SWITCH 1":"Upper left","SWITCH 2":"Upper right","SWITCH 3":"Lower left"}' if i==5 else "",due=day(i+2),sales=f'SO-{500+i//4}',po=f'PO-{600+i//4}',catalog=f'CAT-{701+i}',revision='B',folder=f'Demo / {g} / {pid}',instructions='Review the drawing revision before starting.',crate='Yes' if i%2 else 'No',witness='Yes' if fat else 'No',hipot='Yes',ce='Yes',ul='No',**({'fat':'on'} if fat else {}))
                    c.execute("update work set status='Waiting' where panel=? and area='Wire making'",(pid,))
                    do(9003,'slot',id=pid,version=1,start=day(i-7),end=day(i+1))
                    if i==0:do(pm,'docsign',id=pid,version=2,item=1,result='Confirmed',reason='Demo drawing set B')
                    if fat:route.insert(5,'FAT')
                    if i==3:route.insert(6,'Rework')
                    limit=[3,4,0,6,5,2,5,1,3,6,7,0][i]
                    op=1001+i%3
                    for j,area in enumerate(route[:limit+1]):
                        wid=c.execute('select id from work where panel=? and area=?',(pid,area)).fetchone()[0]
                        def step(who,action,**values):
                            do(who,action,id=wid,version=s.get(c,'work',wid)['version'],**values)
                        if j==limit and i in (2,6):break
                        step(2010,'assign',crew=[1001,1002] if (i,j) in ((0,3),(5,2)) else op)
                        if j==limit and i in (5,11):break
                        step(op,'start')
                        if j==limit and i in (0,1,8):
                            step(op,'report',department='Quality' if i==1 else 'Engineering',issue={0:'Confirm label layout against revision B',1:'Review inspection record before release',8:'Confirm updated parts list'}[i])
                            if i:
                                car=c.execute('select max(id) from cars').fetchone()[0]
                                do(2002 if i==1 else 2001,'ack',id=car,version=1)
                                if i==8:do(2001,'reply',id=car,version=2,answer='Revision B confirmed for the demo.')
                        if i==0 and area=='Pre-wiring':
                            c.execute("update devices set owner='1001',done=? where work=?",(int(s.time.time())-86400,wid))
                        if j<limit or i==10:
                            step(op,'complete',confirm=1,next=route[j+1] if j+1<len(route) else '',correction='Correct label and return to QA' if area=='QA' and i==3 else '')
                    if i==10:do(9003,'closeout',id=pid,version=2,confirm=1)
                do(9001,'issuechange',id='SIM-1101',version=s.get(c,'panels','SIM-1101')['version'],customerpo='PO-DEMO-420',scope='Customer requested an additional ground bar. See revised drawing.')
                demo_work=c.execute("select id from work where panel='SIM-1101' and area='Panel wiring'").fetchone()[0]
                base=int(s.datetime.combine(date.today()-timedelta(days=2),s.datetime.min.time()).timestamp())+9*3600
                for op,minutes in [('1001',45),('1002',30)]:
                    c.execute("insert into labour(uid,work,kind,began,ended,ref,customer) values(?,?,'Customer rework',?,?,?,1)",(op,demo_work,base,base+60*minutes,'CR-1 · PO-DEMO-420'))
                yesterday=date.today()-timedelta(days=1)
                for i in range(3):
                    t=int(s.datetime.combine(yesterday,s.datetime.min.time()).timestamp())+8*3600+s.MARGIN
                    wid=c.execute("select id from work where panel=? and area='Panel wiring'",('SIM-'+str(1101+i),)).fetchone()[0]
                    parts=[('Production',105,''),(s.BREAK,15,''),('Production',120,''),(s.LUNCH,30,''),('Production',90,''),(s.BREAK,15,'')]
                    parts+=[[('Production',105,'')],[('Device inspection',15,'Cart A'),('Out-of-standard task',10,'JOB-1102 · Sort replacement labels · Mixed kit'),('Production',80,'')],[('Manufacturing rework',35,'Labels'),('Gap',20,''),('Production',50,'')]][i]
                    if i==0:
                        parts[0:1]=[('Production',45,'Mounting'),('Production',60,'Device Z1R')]
                        parts[3]=('Production',120,'Device Z2R')
                        parts.insert(1,('Production',30,'Wire making'))
                        parts[-1]=('Production',75,'')
                    if i==2:
                        c.execute("insert into overtime values(?,'08:00','1003',120)",(str(yesterday),))
                        parts.extend([('Production',30,''),(s.BREAK,15,''),('Production',75,'')])
                    for activity,mins,ref in parts:
                        dest=wid
                        if ref.startswith('Device '):
                            dest=c.execute("select id from work where panel='SIM-1101' and area='Pre-wiring'").fetchone()[0]
                            c.execute('update devices set done=? where work=? and tag=?',(t+mins*60,dest,ref[7:]))
                        if ref=='Wire making':
                            dest=c.execute("select id from work where panel='SIM-1101' and area='Wire making'").fetchone()[0]
                            ref=''
                        if ref=='Mounting':
                            dest=c.execute("select id from work where panel='SIM-1101' and area='Mounting'").fetchone()[0]
                            ref=''
                        if activity=='Gap':
                            t+=mins*60
                            continue
                        c.execute('insert into labour(uid,work,kind,began,ended,ref) values(?,?,?,?,?,?)',(str(1001+i),dest if activity in ('Production','Manufacturing rework') else None,activity,t,t+mins*60,ref))
                        if activity=='Out-of-standard task':
                            c.execute("update labour set jobpanel='SIM-1102',task='Sort replacement labels',why='Mixed kit' where id=last_insert_rowid()")
                        t+=mins*60
                pw=c.execute("select * from work where panel='SIM-1106' and area='Pre-wiring'").fetchone()
                c.execute("update work set status='In progress' where id=?",(pw['id'],))
                for index,tag in enumerate(('X1R','X2R','Z3R')):
                    stop=base+3600*(index+2)
                    c.execute("insert into labour(uid,work,kind,began,ended,ref) values('1002',?,'Production',?,?,?)",(pw['id'],stop-1800,stop,'Device '+tag))
                    if index<2:c.execute("update devices set owner='1002',done=? where work=? and tag=?",(stop,pw['id'],tag))
                    else:c.execute("insert into handoffs(device,previous,actor,stamp,note) select id,'1002','1002',?,'First bundle complete. Continue with the second bundle.' from devices where work=? and tag=?",(stop,pw['id'],tag))
                c.execute("insert into offers values(?,'1003',150)",(str(yesterday),))
                for offset in range(7):
                    for ident,mins in [('1001',150),('1002',240),('1003',120)]:
                        if offset==0 or (offset+int(ident))%3:
                            c.execute('insert into offers values(?,?,?)',(day(offset),ident,mins))
                import stations
                for i in range(1,9):
                    c.execute('insert into stations(dept,label) values(?,?)',('Pre-wiring' if i<=4 else 'Panel wiring',f'Bench {i:02}'))
                for i,phase in [(1,'Opening'),(2,'Opening'),(2,'Closing'),(5,'Opening')]:
                    answers=['Pass']*len(stations.ITEMS)
                    if i==2 and phase=='Opening':answers[6]='Fail'
                    person=s.get(c,'users',str(1001+i%3))
                    stations.save(c,i,date.today().isoformat(),'Day',phase,person['id'],person['name'],answers,'Missing tool at startup' if 'Fail' in answers else '',int(s.time.time()))
                import inspection
                inspection.seed(c)
                s.validate(c)
            os.link(s.DB,final)
        finally:s.DB=final
if __name__=='__main__':
    os.umask(0o077)
    with s.make_server('127.0.0.1',8802,s.app,server_class=s.PilotHTTP) as http:
        seed()
        url='http://127.0.0.1:8802/'
        print('PanelFlow V145 demo · fictional data only',url,flush=True)
        threading.Thread(target=s.worker,daemon=True).start()
        webbrowser.open(url)
        try:http.serve_forever()
        except KeyboardInterrupt:pass
