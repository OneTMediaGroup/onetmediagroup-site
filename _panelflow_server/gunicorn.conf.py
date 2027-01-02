import os
bind = '0.0.0.0:' + os.environ.get('PORT', '8080')
workers = 1
threads = 4
accesslog = '-'
errorlog = '-'
timeout = 60
# Keep one process: SQLite and the demo background worker share this service.
