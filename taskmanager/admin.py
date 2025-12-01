from django.contrib import admin

# Register your models here.

# taskmanager/admin.py
from django.contrib import admin
from .models import TaskDefinition, TaskInstance, TaskSchedule, TaskLog


@admin.register(TaskDefinition)
class TaskDefinitionAdmin(admin.ModelAdmin):
    list_display = ['name', 'task_path', 'is_active', 'max_retries', 'created_at']
    list_filter = ['is_active', 'created_at']
    search_fields = ['name', 'task_path', 'description']
    ordering = ['name']


@admin.register(TaskInstance)
class TaskInstanceAdmin(admin.ModelAdmin):
    list_display = ['id', 'task_definition', 'status', 'progress', 'created_at', 'completed_at']
    list_filter = ['status', 'task_definition', 'created_at']
    search_fields = ['id', 'celery_task_id']
    readonly_fields = ['id', 'celery_task_id', 'created_at', 'updated_at']
    ordering = ['-created_at']


@admin.register(TaskSchedule)
class TaskScheduleAdmin(admin.ModelAdmin):
    list_display = ['name', 'task_definition', 'is_active', 'last_run_at', 'run_count']
    list_filter = ['is_active', 'task_definition']
    search_fields = ['name']


@admin.register(TaskLog)
class TaskLogAdmin(admin.ModelAdmin):
    list_display = ['task_instance', 'level', 'message', 'timestamp']
    list_filter = ['level', 'timestamp']
    search_fields = ['message']
    ordering = ['-timestamp']