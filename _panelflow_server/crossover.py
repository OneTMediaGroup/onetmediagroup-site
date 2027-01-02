from html import escape as e
from collections import defaultdict
from datetime import datetime

def load(c,cars):
    live=defaultdict(list);units=defaultdict(list);issues=defaultdict(list)
    for r in c.execute('select * from labour where ended is null and work is not null'):
        live[r['work']].append(r)
    for r in c.execute("""select d.*,h.note,h.previous,h.stamp,h.actor from devices d
        join work w on d.work=w.id left join handoffs h on h.id=(select max(id) from handoffs where device=d.id)
        where w.status not in ('Complete','Waiting') order by d.tag"""):
        units[r['work']].append(r)
    for r in cars:
        if r['status']!='Closed':issues[r['work']].append(r)
    return live,units,issues

def render(data,w,name):
    i=w['id'];live,units,issues=[d[i] for d in data]
    done=sum(bool(d['done']) for d in units)
    pending=0;reserved=0;available=0;notes=[]
    active={(r['uid'],r['ref']) for r in live if r['kind']=='Production'}
    for d in units:
        if d['done']:continue
        tag=e(d['tag'])+(' · '+e(d['location']) if d['location'] else '')
        if d['owner']:
            if (d['owner'],'Device '+d['tag']) not in active:
                reserved+=1
                notes.append('<p><b>'+tag+'</b> · Reserved by '+name(d['owner'])+'</p>')
        elif d['note']:pending+=1
        else:available+=1
        if d['note']:
            by=name(d['previous'])
            if d['actor']!=d['previous']:by+=' · recorded by '+name(d['actor'])
            notes.append('<p><b>'+tag+'</b> · '+('Last note' if d['owner'] else 'Ready to continue')+'<br>'+e(d['note'])+'<br><small>'+by+' · '+datetime.fromtimestamp(d['stamp']).strftime('%b %d, %H:%M')+'</small></p>')
    flags=[]
    if units:flags.append(f'{done}/{len(units)} devices')
    if pending:flags.append(f'{pending} WIP')
    if live:flags.append(f'{len(live)} active')
    if issues:flags.append(str(len(issues))+' CAR'+('s' if len(issues)>1 else ''))
    if w['notes']:flags.append('Note')
    marked=w['status']=='In progress' or live or pending or reserved or issues or w['notes'] or done
    head='<button type="button" class="crossbtn" aria-controls="cross'+str(i)+'" aria-expanded="false" data-wip="'+str(int(bool(marked)))+'">'+(' · '.join(flags) or 'Details')+'</button>'
    operators=''.join('<p><b>'+name(r['uid'])+'</b><br>'+e(r['kind'])+(' · '+e(r['ref']) if r['ref'] else '')+'</p>' for r in live)
    progress=(f'<p>{done} of {len(units)} devices complete · {available} available · {reserved} reserved · {pending} WIP</p>' if units else '')
    if w['notes']:notes.insert(0,'<p>'+e(w['notes'])+'</p>')
    cars=''.join(f'<p><a href="/?view=cars#car{z["id"]}">CAR #{z["id"]}</a> · '+e(z['status'])+'<br>'+e(z['issue'])+'<br><small>'+e(z['dept'])+' · '+(name(z['owner']) if z['owner'] else 'Unclaimed')+'</small></p>' for z in issues)
    sections=[('Working now',operators or '<p>No active timer for this step.</p>'),('Handoff',progress+(''.join(notes) or '<p>No work notes.</p>')),('Open CARs',cars or '<p>None for this step.</p>')]
    return head,'<div class="crossgrid">'+''.join('<div><b>'+title+'</b>'+body+'</div>' for title,body in sections)+'</div>'

def table(rows,extra):
    out='<div class="wrap"><table class="assign130"><thead><tr>'+''.join('<th>'+t+'</th>' for t in ['Panel / project','Job','Operation','Status','Assigned to','Shift details','Actions'])+'</tr></thead><tbody>'
    for row,(i,body) in zip(rows,extra):
        out+='<tr class="crewrow">'+''.join('<td>'+v+'</td>' for v in row)+f'</tr><tr hidden class="crossrow" id="cross{i}"><td colspan="7">{body}</td></tr>'
    return out+f'<tr id="noassign" {"hidden" if rows else ""}><td colspan="7">No matching assignments</td></tr></tbody></table></div>'
