# taskmanager/serializers.py
from rest_framework import serializers
from .models import TaskDefinition, TaskInstance, TaskSchedule, TaskLog, TaskStatus


class TaskDefinitionSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskDefinition
        fields = [
            'id', 'name', 'task_path', 'description', 
            'default_params', 'is_active', 'max_retries', 
            'timeout_seconds', 'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']


class TaskLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskLog
        fields = ['id', 'level', 'message', 'extra_data', 'timestamp']
        read_only_fields = ['id', 'timestamp']


class TaskInstanceSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source='task_definition.name', read_only=True)
    duration = serializers.SerializerMethodField()
    logs = TaskLogSerializer(many=True, read_only=True)
    
    class Meta:
        model = TaskInstance
        fields = [
            'id', 'task_definition', 'task_name', 'celery_task_id',
            'status', 'priority', 'progress', 'progress_message',
            'current_step', 'total_steps', 'params', 'result',
            'error_message', 'traceback', 'scheduled_at', 'is_recurring',
            'cron_expression', 'created_at', 'updated_at', 'started_at',
            'completed_at', 'created_by', 'retry_count', 'max_retries',
            'duration', 'logs'
        ]
        read_only_fields = [
            'id', 'celery_task_id', 'status', 'progress', 
            'progress_message', 'current_step', 'total_steps',
            'result', 'error_message', 'traceback', 'created_at',
            'updated_at', 'started_at', 'completed_at', 'retry_count'
        ]
    
    def get_duration(self, obj):
        return obj.duration


class TaskInstanceCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating new task instances"""
    
    class Meta:
        model = TaskInstance
        fields = [
            'task_definition', 'params', 'priority', 
            'scheduled_at', 'is_recurring', 'cron_expression'
        ]
    
    def create(self, validated_data):
        validated_data['created_by'] = self.context['request'].user
        return super().create(validated_data)


class TaskScheduleSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source='task_definition.name', read_only=True)
    
    class Meta:
        model = TaskSchedule
        fields = [
            'id', 'name', 'task_definition', 'task_name', 'is_active',
            'interval_seconds', 'cron_minute', 'cron_hour',
            'cron_day_of_week', 'cron_day_of_month', 'cron_month',
            'params', 'priority', 'last_run_at', 'next_run_at',
            'run_count', 'created_at', 'updated_at', 'created_by'
        ]
        read_only_fields = [
            'id', 'last_run_at', 'next_run_at', 'run_count',
            'created_at', 'updated_at', 'created_by'
        ]


class TaskControlSerializer(serializers.Serializer):
    """Serializer for task control actions"""
    action = serializers.ChoiceField(choices=['start', 'stop', 'restart', 'pause', 'resume'])
    task_id = serializers.UUIDField(required=False)


class ScheduleConfigSerializer(serializers.Serializer):
    """Serializer for schedule configuration"""
    schedule_type = serializers.ChoiceField(choices=['interval', 'cron', 'one_time'])
    interval_seconds = serializers.IntegerField(min_value=1, required=False)
    cron_expression = serializers.CharField(required=False)
    run_at = serializers.DateTimeField(required=False)