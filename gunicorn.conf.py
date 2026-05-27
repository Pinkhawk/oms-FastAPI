import multiprocessing

# Server
bind    = "0.0.0.0:8000"
workers = multiprocessing.cpu_count() * 2 + 1
worker_class = "uvicorn.workers.UvicornWorker"
threads      = 2
timeout      = 120
keepalive    = 5

# Logging
accesslog  = "-"
errorlog   = "-"
loglevel   = "info"
access_log_format = '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %(D)s'

# Reload in dev
reload = False
