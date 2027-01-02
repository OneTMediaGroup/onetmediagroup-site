const $=s=>document.querySelector(s), main=$('main[data-rev]');
const board=$('[data-display]');
if(board){
 const area=$('#area');
 function filterBoard(){board.querySelectorAll('tbody tr').forEach(r=>r.hidden=!!area.value&&r.cells[2]?.textContent!==area.value)}
 area.onchange=filterBoard;
 setInterval(async()=>{
  try{
   const res=await fetch('/display',{cache:'no-store'});
   const next=new DOMParser().parseFromString(await res.text(),'text/html').querySelector('#board');
   if(next?.closest("main")?.querySelector(".drawlink a")?.getAttribute("href")!==board.querySelector(".drawlink a")?.getAttribute("href"))return location.reload()
   if(!next)return location.replace('/');
   $('#board').replaceWith(next);filterBoard()
  }catch{$('#board').textContent='Connection lost. Reconnecting…'}
 },10000)
}
if(main){
 const token=$('[name=csrf]').value;
 let deadline=Date.now()+Number(main.dataset.left)*1000, last=0, leaving=false;
 function lock(){
  if(leaving)return;
  leaving=true;document.body.replaceChildren();location.replace(main.dataset.target)
 }
 function checkTime(){
  if(Date.now()>=deadline)lock()
 }
 setInterval(checkTime,500);
 window.addEventListener('pageshow',e=>{if(e.persisted)location.reload();else checkTime()});
 document.addEventListener('visibilitychange',checkTime);
 async function touch(ev){
  if(!ev.isTrusted||document.hidden||leaving)return;
  checkTime();
  let now=Date.now();
  if(leaving||now-last<10000&&deadline-now>20000)return;
  last=now;
  try{
   const res=await fetch('/active',{method:'POST',body:new URLSearchParams({csrf:token})});
   if(!res.ok)return lock();
   deadline=now+Number(await res.text())*1000
  }catch{last=0}
 }
 for(const type of ['pointerdown','keydown','input','wheel','touchstart'])document.addEventListener(type,touch,{passive:true});

 let dirty=false;
 document.addEventListener('input',ev=>{if(ev.target.closest('form'))dirty=true});
 const crew=[...document.querySelectorAll('.crewrow')]
 function expand(row,on){
  row.querySelector('.crossbtn').setAttribute('aria-expanded',String(on))
  row.nextElementSibling.hidden=row.hidden||!on
 }
 function caption(){
  if($('#expandwip'))$('#expandwip').textContent=crew.some(r=>!r.hidden&&r.nextElementSibling.hidden)||!crew.some(r=>!r.hidden)?'Expand visible rows':'Collapse visible rows'
 }
 crew.forEach(row=>row.querySelector('.crossbtn').onclick=()=>{expand(row,row.nextElementSibling.hidden);caption()})
 $('#expandwip')?.addEventListener('click',()=>{
  const visible=crew.filter(r=>!r.hidden),on=visible.some(r=>r.nextElementSibling.hidden)
  visible.forEach(r=>expand(r,on));caption()
 })
 $('#onlywip')?.addEventListener('change',filter)
 function filter(){
  const q=$('#q')?.value.toLowerCase()||'',area=$('#area')?.value;
  if($('#onlywip')){
   for(const row of crew){
    const btn=row.querySelector('.crossbtn')
    const text=[...row.cells].slice(0,6).map(c=>c.textContent).join(' ')+' '+row.nextElementSibling.textContent
    row.hidden=($('#onlywip').checked&&btn.dataset.wip!=='1')||(!!area&&row.cells[2].textContent!==area)||!text.toLowerCase().includes(q)
    expand(row,btn.getAttribute('aria-expanded')==='true')
   }
   $('#noassign').hidden=crew.some(r=>!r.hidden)
   caption();return
  }
  document.querySelectorAll('main > .wrap tbody tr').forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q)||!!area&&r.cells[2]?.textContent!==area)
 }
 $('#q')?.addEventListener('input',filter);$('#area')?.addEventListener('change',filter);
 setInterval(async()=>{
  try{
   let sent=Date.now(),res=await fetch('/revision',{cache:'no-store',headers:{'X-Page':main.dataset.page}});
   if(!res.ok)return lock();
   deadline=Math.max(deadline,sent+Number(res.headers.get('X-Remaining'))*1000);
   if(await res.text()!==main.dataset.rev){
    if(dirty||$("dialog[open]")||$('.crossbtn[aria-expanded=true]')||$('#onlywip')?.checked||$('details[open]')||$('#q')?.value||$('#area')?.value){$('#live').textContent='Updates available · Refresh after editing';return}
    location.reload()
   }else $('#live').textContent='Connected'
  }catch{$('#live').textContent='Connection lost · Check before saving'}
 },5000)
}
document.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{
 const url=b.previousElementSibling.href
 try{await navigator.clipboard.writeText(url);b.textContent='Copied';setTimeout(()=>b.textContent='Copy link',1800)}
 catch{prompt('Copy workspace link',url)}
})
const picture=$('#picture')
if(picture){
 const form=picture.form,submit=form.querySelector('button'),info=$('#feedback')
 submit.disabled=true
 let version=0
 picture.onchange=async()=>{
  const file=picture.files[0],rev=++version
  submit.disabled=true;form.elements.image.value='';info.textContent=''
  if(!file)return
  try{
   if(file.size>5242880||!['image/png','image/jpeg','image/webp'].includes(file.type))throw Error()
   const img=await createImageBitmap(file)
   if(version!==rev){img.close();return}
   const canvas=document.createElement('canvas'),ratio=Math.min(1,1000/img.width,280/img.height)
   canvas.width=Math.max(1,Math.round(img.width*ratio));canvas.height=Math.max(1,Math.round(img.height*ratio))
   canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);img.close()
   const data=canvas.toDataURL('image/png')
   if(data.length>349540)throw Error()
   info.replaceChildren(canvas);form.elements.image.value=data;submit.disabled=false
  }catch{if(rev===version)info.textContent='Choose a smaller PNG, JPEG or WebP logo (5 MB input, 256 KB after resizing).'}
 }
}
let dragged
document.querySelectorAll('.sort form').forEach(form=>{
 const tr=form.closest('tr')
 tr.draggable=true
 tr.ondragstart=ev=>{dragged=form;ev.dataTransfer.setData('text/plain',form.elements.namedItem('id').value)}
 tr.ondragend=()=>dragged=null
 tr.ondragover=ev=>{if(dragged)ev.preventDefault()}
 tr.ondrop=ev=>{
  ev.preventDefault()
  if(!dragged||dragged===form)return
  const field=document.createElement('input')
  field.type='hidden';field.name='target';field.value=form.elements.namedItem('id').value
  dragged.appendChild(field);dragged.requestSubmit()
 }
})
document.querySelectorAll('form').forEach(f=>{
 const a=f.elements.namedItem('action')?.value
 if(['permissions','employee','rolestate','deptstate','toggle','import'].includes(a)){
  f.addEventListener('submit',ev=>{
   const msg=a==='import'?'Import all rows from this CSV?':a==='permissions'?'Apply these permissions and sign out everyone with this role?':'Confirm this change to '+f.elements.namedItem('id').value+'?'
   if(!confirm(msg))ev.preventDefault()
  })
 }
})
if(location.search==='?view=setup'){
 const y=sessionStorage.getItem('setupScroll')
 if(y!==null){sessionStorage.removeItem('setupScroll');scrollTo(0,Number(y))}
 document.querySelectorAll('form').forEach(f=>{
  if(f.elements.namedItem('action')?.value==='review')f.addEventListener('submit',()=>sessionStorage.setItem('setupScroll',String(scrollY)))
 })
}
document.querySelector('#printjob')?.addEventListener('click',()=>window.print())
const elapsed=document.getElementById('elapsed')
if(elapsed){
 const epoch=Date.now()-Number(elapsed.dataset.seconds)*1000
 const tick=()=>{
  let n=Math.max(0,Math.floor((Date.now()-epoch)/1000))
  elapsed.textContent=[Math.floor(n/3600),Math.floor(n/60)%60,n%60].map(v=>String(v).padStart(2,'0')).join(':')
 }
 tick();setInterval(tick,1000)
}
document.querySelectorAll('form').forEach(f=>{if(f.elements.namedItem('action')?.value==='markbulk')f.onsubmit=()=>confirm('Mark filtered recorded and corrected entries reviewed? Running and flagged entries stay open.')})
document.querySelectorAll('[data-running]').forEach(el=>{
 const start=Date.now()-Number(el.dataset.running)*1000
 setInterval(()=>{const n=Math.floor((Date.now()-start)/1000);el.textContent=[Math.floor(n/3600),Math.floor(n/60)%60,n%60].map(x=>String(x).padStart(2,'0')).join(':')},1000)
})
document.querySelectorAll('.items113').forEach(items=>{
 const status=document.createElement('span')
 items.prepend(status)
 function tally(){status.textContent=items.querySelectorAll('input:checked').length+' / '+items.querySelectorAll('[role=group]').length+' checked · '}
 items.addEventListener('change',tally);tally()
 items.closest('form').addEventListener('submit',ev=>{if(!confirm('Submit '+items.querySelector('b').textContent+' under your name?'))ev.preventDefault()})
})
document.querySelectorAll('.sheet .entry tr').forEach(row=>{
 const result=row.querySelector('.results');
 if(!result)return;
 function update(){
  const value=result.querySelector(':checked')?.value;
  row.querySelector('input[name^=n]').required=value==='Reject';
  row.querySelectorAll('input[name^=tool],input[name^=due]').forEach(el=>el.required=value!=='N/A');
 }
 result.addEventListener('change',update);update()
})
document.querySelector('.sheet .entry form')?.addEventListener('submit',async ev=>{
 ev.preventDefault()
 const f=ev.currentTarget, field=f.elements.signer, msg=f.querySelector('[role=alert]'), btn=f.querySelector('button')
 if(btn.disabled)return
 const body=new URLSearchParams(new FormData(f))
 field.value=''
 btn.disabled=true
 msg.textContent=''
 try{
  const res=await fetch(location.href,{method:'POST',body})
  if(res.ok && res.redirected){location.replace(res.url);return}
  const doc=new DOMParser().parseFromString(await res.text(),'text/html')
  msg.textContent=doc.querySelector('main h1 + p')?.textContent || 'Check your session before signing again.'
 }catch{msg.textContent='Could not confirm the save. Check the signed history before retrying.'}
 btn.disabled=false
 field.focus()
})
const help=document.querySelector('#folderhelp')
if(help){
 document.querySelector('[data-network]').addEventListener('click',()=>help.hidden=false)
 const input=help.querySelector('input'),copy=help.querySelector('button')
 copy.onclick=async()=>{
  try{await navigator.clipboard.writeText(input.value);copy.textContent='Copied'}
  catch{input.focus();input.select();copy.textContent='Press Ctrl+C to copy'}
 }
}
function previewDevices(raw){
 const rows=raw.trim().split(/\r\n?|\n/),items=[],seen=new Set(),repeats=new Set(),totals=new Map(),counts=new Map()
 if(/^(device( tag| id| name)?|tag)$/i.test(rows[0].trim()))rows.shift()
 for(const row of rows)for(const part of row.split(',')){
  const t=part.trim()
  if(!t)continue
  const m=t.match(/^(.+?)(?: +[xX] *| *[×*] *)([0-9]{1,4})$/)
  const name=(m?m[1]:t).trim(),qty=m?Number(m[2]):1
  if(!/^[A-Za-z0-9][A-Za-z0-9 ._:/()-]{0,49}$/.test(name)||!qty||items.length+qty>1000)return {error:'Check device names and quantities. Maximum 1,000 devices per panel.'}
  const tag=name.toUpperCase().replace(/ +/g,' ')
  if(seen.has(tag))repeats.add(tag)
  seen.add(tag);totals.set(tag,(totals.get(tag)||0)+qty)
  for(let i=0;i<qty;i++)items.push(tag)
 }
 const labels=items.map(tag=>{
  counts.set(tag,(counts.get(tag)||0)+1)
  return totals.get(tag)>1?tag+' '+counts.get(tag):tag
 })
 if(new Set(labels).size!==labels.length)return {error:'A numbered device conflicts with an existing name. Use distinct labels.'}
 return {labels,repeats:[...repeats]}
}
document.querySelectorAll('.tagimport').forEach(box=>{
 const input=box.querySelector('textarea'),skip=box.querySelector('[name=untagged]'),ok=box.querySelector('[name=repeatok]'),output=box.querySelector('.locations'),summary=box.querySelector('.tagcount'),positions=box.querySelector('[name=positions]'),warn=box.querySelector('.repeatwarn')
 const saved=new Map()
 function update(){
  for(const f of output.querySelectorAll("input"))saved.set(f.dataset.tag,f.value)
  input.disabled=skip.checked;input.required=!skip.checked
  ok.checked=false;ok.required=false;ok.disabled=true;warn.hidden=true
  output.replaceChildren();positions.value='';summary.textContent=''
  if(skip.checked)return
  const {labels=[],repeats=[],error}=previewDevices(input.value)
  input.setCustomValidity(error||(!labels.length?'Enter devices or select no device tracking.':''))
  summary.textContent=error||labels.length+' devices'+(repeats.length?' · Repeated entries: '+repeats.join(', '):'')
  if(repeats.length){warn.hidden=false;ok.disabled=false;ok.required=true}
  for(const tag of labels){
   const label=document.createElement('label'),field=document.createElement('input')
   field.maxLength=120;field.placeholder='Location (optional)';field.dataset.tag=tag;field.value=saved.get(tag)||''
   label.append(tag,field);output.append(label)
  }
 }
 function sync(){
  positions.value=JSON.stringify(Object.fromEntries([...output.querySelectorAll('input')].filter(f=>f.value.trim()).map(f=>[f.dataset.tag,f.value.trim()])))
 }
 input.addEventListener('input',update);skip.addEventListener('change',update);box.closest('form').addEventListener('submit',sync);update()
})

for(const btn of document.querySelectorAll('[data-popup]')){
 btn.onclick=()=>document.getElementById(btn.dataset.popup).showModal()
}
for(const dialog of document.querySelectorAll('.otbox')){
 dialog.querySelector('[data-close]').onclick=()=>dialog.close()
 const choice=dialog.querySelector('[name=decision]')
 if(!choice)continue
 choice.required=true
 const amount=dialog.querySelector('[name=amount]')
 if(amount)choice.onchange=()=>{
   amount.disabled=amount.parentElement.hidden=choice.value!=='adjust'
   if(!amount.disabled)amount.select()
 }
 dialog.onclose=()=>{choice.form.reset();if(amount)choice.onchange()}
 choice.form.addEventListener('submit',()=>sessionStorage.setItem('otpos',JSON.stringify([choice.form.elements.day.value,scrollY,document.querySelector('.otweek .wrap').scrollLeft])))
}
if($('.otweek')){
 const pos=JSON.parse(sessionStorage.getItem('otpos')||'null')
 sessionStorage.removeItem('otpos')
 if(pos&&location.search.includes('saved=1')&&location.search.includes('ot='+pos[0])){
   scrollTo(0,pos[1]);$('.otweek .wrap').scrollLeft=pos[2]
 }
}

for (const label of document.querySelectorAll('[data-att-time]')) {
  const input = label.querySelector('input')
  const status = input.form.elements.namedItem('status')
  function updateAttendanceTime() {
    const show = label.dataset.attTime.split('|').includes(status.value)
    label.hidden = !show
    input.disabled = !show
    input.required = show
  }
  status.addEventListener('change', updateAttendanceTime)
  updateAttendanceTime()
}
for(const dialog of document.querySelectorAll('.att143')){
 dialog.addEventListener('close',()=>{
   const form=dialog.querySelector('form')
   if(form)form.reset()
   dialog.querySelector('[name=status]')?.dispatchEvent(new Event('change'))
 })
}
for(const block of document.querySelectorAll('[data-vac]')){
 const form=block.closest('form'), {status,position,vstart,vhours}=form.elements
 function updateVacation(){
   const on=status.value==='Vacation (hours)'
   block.hidden=!on
   position.disabled=vhours.disabled=!on
   vhours.required=on
   vstart.required=on&&position.value==='Specific time'
   vstart.disabled=vstart.parentElement.hidden=!vstart.required
 }
 status.addEventListener('change',updateVacation)
 position.addEventListener('change',updateVacation)
 updateVacation()
}
