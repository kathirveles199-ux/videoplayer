# Gunicorn reads this file automatically, so the Render start command stays the same.
# The default worker handles one request at a time, so one person's video would block everyone else.
worker_class = "gthread"
workers = 1
threads = 16
timeout = 120
