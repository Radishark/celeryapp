from django.db import models

# Create your models here.

# taskmanager/models.py
import uuid
from django.db import models
from django.utils import timezone
from django.contrib.auth import get_user_model

User = get_user_model()


class TaskStatus(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    RUNNING = 'RUNNING', 'Running'
    COMPLETED = 'COMPLETED', 'Completed'
    FAILED = 'FAILED', 'Failed'
    STOPPED = 'STOPPED', 'Stopped'
    REVOKED = 'REVOKED', 'Revoked'
    SCHEDULED = 'SCHEDULED', 'Scheduled'
    PAUSED = 'PAUSED', 'Paused'


class TaskPriority(models.IntegerChoices):
    LOW = 1, 'Low'
    NORMAL = 5, 'Normal'
    HIGH = 10, 'High'
    CRITICAL = 15, 'Critical'


class TaskDefinition(models.Model):
    """Defines available task types that can be executed"""
    name = models.CharField(max_length=255, unique=True)
    task_path = models.CharField(max_length=500, help_text="Full path to the Celery task")
    description = models.TextField(blank=True)
    default_params = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    max_retries = models.PositiveIntegerField(default=3)
    timeout_seconds = models.PositiveIntegerField(default=3600)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Task Definition'
        verbose_name_plural = 'Task Definitions'

    def __str__(self):
        return self.name


class TaskInstance(models.Model):
    """Represents an individual task execution instance"""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    task_definition = models.ForeignKey(
        TaskDefinition, 
        on_delete=models.CASCADE, 
        related_name='instances'
    )
    celery_task_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    
    status = models.CharField(
        max_length=20,
        choices=TaskStatus.choices,
        default=TaskStatus.PENDING,
        db_index=True
    )
    priority = models.IntegerField(
        choices=TaskPriority.choices,
        default=TaskPriority.NORMAL
    )
    
    # Progress tracking
    progress = models.FloatField(default=0.0)  # 0-100
    progress_message = models.TextField(blank=True)
    current_step = models.PositiveIntegerField(default=0)
    total_steps = models.PositiveIntegerField(default=100)
    
    # Task parameters and results
    params = models.JSONField(default=dict, blank=True)
    result = models.JSONField(null=True, blank=True)
    error_message = models.TextField(blank=True)
    traceback = models.TextField(blank=True)
    
    # Scheduling
    scheduled_at = models.DateTimeField(null=True, blank=True)
    is_recurring = models.BooleanField(default=False)
    cron_expression = models.CharField(max_length=100, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    
    # User tracking
    created_by = models.ForeignKey(
        User, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='created_tasks'
    )
    
    # Retry tracking
    retry_count = models.PositiveIntegerField(default=0)
    max_retries = models.PositiveIntegerField(default=3)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Task Instance'
        verbose_name_plural = 'Task Instances'
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['celery_task_id']),
            models.Index(fields=['scheduled_at']),
        ]

    def __str__(self):
        return f"{self.task_definition.name} - {self.id}"

    @property
    def duration(self):
        """Calculate task duration"""
        if self.started_at:
            end_time = self.completed_at or timezone.now()
            return (end_time - self.started_at).total_seconds()
        return None

    def update_progress(self, progress, message='', current_step=None, total_steps=None):
        """Update task progress"""
        self.progress = min(max(progress, 0), 100)
        self.progress_message = message
        if current_step is not None:
            self.current_step = current_step
        if total_steps is not None:
            self.total_steps = total_steps
        self.save(update_fields=['progress', 'progress_message', 'current_step', 'total_steps', 'updated_at'])


class TaskSchedule(models.Model):
    """Manages scheduled/recurring tasks"""
    name = models.CharField(max_length=255)
    task_definition = models.ForeignKey(
        TaskDefinition,
        on_delete=models.CASCADE,
        related_name='schedules'
    )
    
    # Schedule configuration
    is_active = models.BooleanField(default=True)
    interval_seconds = models.PositiveIntegerField(null=True, blank=True)
    cron_minute = models.CharField(max_length=64, default='*')
    cron_hour = models.CharField(max_length=64, default='*')
    cron_day_of_week = models.CharField(max_length=64, default='*')
    cron_day_of_month = models.CharField(max_length=64, default='*')
    cron_month = models.CharField(max_length=64, default='*')
    
    # Task configuration
    params = models.JSONField(default=dict, blank=True)
    priority = models.IntegerField(
        choices=TaskPriority.choices,
        default=TaskPriority.NORMAL
    )
    
    # Beat integration
    periodic_task = models.OneToOneField(
        'django_celery_beat.PeriodicTask',
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )
    
    # Tracking
    last_run_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    run_count = models.PositiveIntegerField(default=0)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Task Schedule'
        verbose_name_plural = 'Task Schedules'

    def __str__(self):
        return f"{self.name} - {self.task_definition.name}"


class TaskLog(models.Model):
    """Detailed logging for task execution"""
    class LogLevel(models.TextChoices):
        DEBUG = 'DEBUG', 'Debug'
        INFO = 'INFO', 'Info'
        WARNING = 'WARNING', 'Warning'
        ERROR = 'ERROR', 'Error'
        CRITICAL = 'CRITICAL', 'Critical'

    task_instance = models.ForeignKey(
        TaskInstance,
        on_delete=models.CASCADE,
        related_name='logs'
    )
    level = models.CharField(max_length=10, choices=LogLevel.choices, default=LogLevel.INFO)
    message = models.TextField()
    extra_data = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']
        verbose_name = 'Task Log'
        verbose_name_plural = 'Task Logs'

    def __str__(self):
        return f"[{self.level}] {self.task_instance_id}: {self.message[:50]}"