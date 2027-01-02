from urllib.parse import urlsplit,quote
from html import escape
import re
def address(path):
    if not path:return ''
    if not any(ord(x)<32 for x in path):
        if re.match(r'^https://',path,re.I) and '\\' not in path:
            u=urlsplit(path)
            if u.hostname and not u.username and '@' not in u.netloc and re.fullmatch(r'[a-zA-Z0-9._-]+(:[0-9]+)?',u.netloc) and (u.port is None or u.port>0):
                return path
        p=path.replace('\\','/')
        if re.fullmatch(r'//[a-zA-Z0-9_.-]+/[^:*?"<>|]+',p) or re.fullmatch(r'[a-zA-Z]:/[^:*?"<>|]+',p):
            return ('file:' if p.startswith('//') else 'file:///')+quote(p,safe='/:')
    raise ValueError('Use an HTTPS folder link, a shared network path or a mapped drive path.')
def button(c):
    row=c.execute("select value from settings where id='drawings'").fetchone()
    if not row or not row[0]:return ''
    path=row[0];url=address(path)
    extra=''
    if url.startswith('file:'):
        extra=' data-network="1"'
        extra+=' title="Open shared folder and show the path for File Explorer"'
    tip='<div id="folderhelp" hidden>Folder didn’t open? Paste this path into File Explorer. <input readonly aria-label="Shared folder path" value="'+escape(path)+'"><button type="button">Copy path</button></div>' if extra else ''
    return '<span class="drawlink"><a target="_blank" rel="noopener noreferrer" href="'+escape(url)+'"'+extra+'>Wire lists &amp; drawings ↗</a>'+tip+'</span>'
