# myproject/celery.py
import os
from celery import Celery
from celery.signals import (
    task_prerun, task_postrun, task_failure, 
    task_success, task_revoked, worker_ready
)
from django.conf import settings

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'myproject.settings')

app = Celery('myproject')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()

# Celery Beat schedule for periodic tasks
app.conf.beat_schedule = {
    'cleanup-old-tasks': {
        'task': 'taskmanager.tasks.cleanup_old_tasks',
        'schedule': 3600.0,  # Every hour
    },
}


@app.task(bind=True, ignore_result=True)
def debug_task(self):
    print(f'Request: {self.request!r}')