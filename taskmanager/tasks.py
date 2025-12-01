# taskmanager/tasks.py
import time
import logging
import traceback
from celery import shared_task, current_task
from celery.exceptions import Ignore, Reject
from celery.signals import task_prerun, task_postrun, task_failure, task_success, task_revoked
from django.utils import timezone
from django.core.cache import cache
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)


def send_task_update(task_instance_id, data):
    """Send real-time updates via WebSocket"""
    channel_layer = get_channel_layer()
    async_to_sync(channel_layer.group_send)(
        'task_updates',
        {
            'type': 'task_update',
            'task_id': str(task_instance_id),
            'data': data
        }
    )


def update_task_progress(task_instance_id, progress, message='', current_step=None, total_steps=None):
    """Update task progress in database and notify via WebSocket"""
    from .models import TaskInstance
    
    try:
        task = TaskInstance.objects.get(id=task_instance_id)
        task.progress = progress
        task.progress_message = message
        if current_step is not None:
            task.current_step = current_step
        if total_steps is not None:
            task.total_steps = total_steps
        task.save(update_fields=['progress', 'progress_message', 'current_step', 'total_steps', 'updated_at'])
        
        # Send WebSocket update
        send_task_update(task_instance_id, {
            'status': task.status,
            'progress': progress,
            'message': message,
            'current_step': task.current_step,
            'total_steps': task.total_steps,
        })
    except TaskInstance.DoesNotExist:
        logger.warning(f"Task instance {task_instance_id} not found for progress update")


class TaskLogger:
    """Helper class to log task execution details"""
    
    def __init__(self, task_instance_id):
        self.task_instance_id = task_instance_id
    
    def log(self, level, message, extra_data=None):
        from .models import TaskLog, TaskInstance
        
        try:
            task_instance = TaskInstance.objects.get(id=self.task_instance_id)
            TaskLog.objects.create(
                task_instance=task_instance,
                level=level,
                message=message,
                extra_data=extra_data or {}
            )
        except TaskInstance.DoesNotExist:
            logger.warning(f"Cannot log for non-existent task: {self.task_instance_id}")
    
    def debug(self, message, extra_data=None):
        self.log('DEBUG', message, extra_data)
    
    def info(self, message, extra_data=None):
        self.log('INFO', message, extra_data)
    
    def warning(self, message, extra_data=None):
        self.log('WARNING', message, extra_data)
    
    def error(self, message, extra_data=None):
        self.log('ERROR', message, extra_data)


@shared_task(bind=True, name='taskmanager.execute_task')
def execute_task(self, task_instance_id, **kwargs):
    """Generic task executor that wraps task logic"""
    from .models import TaskInstance, TaskStatus
    
    try:
        task_instance = TaskInstance.objects.select_related('task_definition').get(id=task_instance_id)
    except TaskInstance.DoesNotExist:
        logger.error(f"Task instance {task_instance_id} not found")
        raise Ignore()
    
    # Check if task was revoked
    if cache.get(f'task_revoked_{task_instance_id}'):
        task_instance.status = TaskStatus.REVOKED
        task_instance.save()
        raise Ignore()
    
    task_logger = TaskLogger(task_instance_id)
    
    try:
        # Update task status to running
        task_instance.celery_task_id = self.request.id
        task_instance.status = TaskStatus.RUNNING
        task_instance.started_at = timezone.now()
        task_instance.save()
        
        task_logger.info(f"Task started: {task_instance.task_definition.name}")
        
        # Send WebSocket update
        send_task_update(task_instance_id, {
            'status': TaskStatus.RUNNING,
            'started_at': task_instance.started_at.isoformat(),
        })
        
        # Get task function and execute
        task_path = task_instance.task_definition.task_path
        module_path, func_name = task_path.rsplit('.', 1)
        
        import importlib
        module = importlib.import_module(module_path)
        task_func = getattr(module, func_name)
        
        # Execute the actual task
        result = task_func(
            task_instance_id=str(task_instance_id),
            **task_instance.params
        )
        
        # Update on success
        task_instance.status = TaskStatus.COMPLETED
        task_instance.progress = 100
        task_instance.completed_at = timezone.now()
        task_instance.result = result
        task_instance.save()
        
        task_logger.info("Task completed successfully")
        
        send_task_update(task_instance_id, {
            'status': TaskStatus.COMPLETED,
            'progress': 100,
            'completed_at': task_instance.completed_at.isoformat(),
            'result': result,
        })
        
        return result
        
    except Exception as exc:
        task_instance.status = TaskStatus.FAILED
        task_instance.error_message = str(exc)
        task_instance.traceback = traceback.format_exc()
        task_instance.completed_at = timezone.now()
        task_instance.save()
        
        task_logger.error(f"Task failed: {str(exc)}", {'traceback': traceback.format_exc()})
        
        send_task_update(task_instance_id, {
            'status': TaskStatus.FAILED,
            'error': str(exc),
            'completed_at': task_instance.completed_at.isoformat(),
        })
        
        # Retry logic
        if task_instance.retry_count < task_instance.max_retries:
            task_instance.retry_count += 1
            task_instance.status = TaskStatus.PENDING
            task_instance.save()
            
            raise self.retry(exc=exc, countdown=60 * task_instance.retry_count)
        
        raise


@shared_task(name='taskmanager.sample_long_running_task')
def sample_long_running_task(task_instance_id, duration=30, steps=10, **kwargs):
    """Sample task that demonstrates progress tracking"""
    step_duration = duration / steps
    
    for i in range(steps):
        # Check for revocation
        if cache.get(f'task_revoked_{task_instance_id}'):
            logger.info(f"Task {task_instance_id} was revoked")
            return {'status': 'revoked', 'step': i}
        
        # Simulate work
        time.sleep(step_duration)
        
        # Update progress
        progress = ((i + 1) / steps) * 100
        update_task_progress(
            task_instance_id,
            progress=progress,
            message=f"Processing step {i + 1} of {steps}",
            current_step=i + 1,
            total_steps=steps
        )
    
    return {
        'status': 'completed',
        'steps_completed': steps,
        'duration': duration
    }


@shared_task(name='taskmanager.data_processing_task')
def data_processing_task(task_instance_id, data_size=1000, **kwargs):
    """Sample data processing task with progress tracking"""
    batch_size = 100
    total_batches = (data_size + batch_size - 1) // batch_size
    processed = 0
    
    for batch in range(total_batches):
        if cache.get(f'task_revoked_{task_instance_id}'):
            return {'status': 'revoked', 'processed': processed}
        
        # Simulate batch processing
        current_batch_size = min(batch_size, data_size - processed)
        time.sleep(0.5)  # Simulate processing time
        processed += current_batch_size
        
        progress = (processed / data_size) * 100
        update_task_progress(
            task_instance_id,
            progress=progress,
            message=f"Processed {processed} of {data_size} items",
            current_step=processed,
            total_steps=data_size
        )
    
    return {
        'status': 'completed',
        'items_processed': processed
    }


@shared_task(name='taskmanager.cleanup_old_tasks')
def cleanup_old_tasks():
    """Periodic task to clean up old completed tasks"""
    from .models import TaskInstance, TaskStatus
    from datetime import timedelta
    
    cutoff_date = timezone.now() - timedelta(days=30)
    deleted_count, _ = TaskInstance.objects.filter(
        status__in=[TaskStatus.COMPLETED, TaskStatus.FAILED],
        completed_at__lt=cutoff_date
    ).delete()
    
    logger.info(f"Cleaned up {deleted_count} old task instances")
    return {'deleted_count': deleted_count}


# Signal handlers for Celery events
@task_prerun.connect
def task_prerun_handler(sender=None, task_id=None, task=None, args=None, kwargs=None, **other):
    """Handle task pre-run signal"""
    logger.debug(f"Task {task_id} is about to start")


@task_postrun.connect
def task_postrun_handler(sender=None, task_id=None, task=None, args=None, kwargs=None, retval=None, state=None, **other):
    """Handle task post-run signal"""
    logger.debug(f"Task {task_id} completed with state: {state}")


@task_failure.connect
def task_failure_handler(sender=None, task_id=None, exception=None, args=None, kwargs=None, traceback=None, **other):
    """Handle task failure signal"""
    logger.error(f"Task {task_id} failed with exception: {exception}")


@task_revoked.connect
def task_revoked_handler(sender=None, request=None, terminated=None, signum=None, expired=None, **other):
    """Handle task revoked signal"""
    if request:
        logger.info(f"Task {request.id} was revoked")