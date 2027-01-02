"""Railway entry point for the shared fictional PanelFlow demo."""
import os
import threading
from pathlib import Path

os.umask(0o077)
if not os.environ.get('PF_DEMO_ORIGIN'):
    raise RuntimeError('Set PF_DEMO_ORIGIN to the public HTTPS service origin')
if not os.environ.get('PF_DEMO_DATA_DIR'):
    raise RuntimeError('Mount persistent storage and set PF_DEMO_DATA_DIR')
Path(os.environ['PF_DEMO_DATA_DIR']).mkdir(parents=True, exist_ok=True)
import demo

demo.seed()
threading.Thread(target=demo.s.worker, daemon=True).start()
threading.Thread(target=demo.s.backup_loop, daemon=True).start()
def app(env, start):
    if env.get('PATH_INFO') == '/healthz' and env.get('REQUEST_METHOD') == 'GET':
        start('200 OK', [('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
        return [b'PanelFlow v145 ready']
    return demo.s.app(env, start)
