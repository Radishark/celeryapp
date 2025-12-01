from django.shortcuts import render

# Create your views here.

# taskmanager/views.py
import json
from django.shortcuts import render, get_object_or_404
from django.views.generic import TemplateView
from django.utils import timezone
from django.core.cache import cache
from django.db.models import Count, Avg, Q
from rest_framework import viewsets, status
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView
from celery import current_app
from celery.result import AsyncResult
from django_celery_beat.models import PeriodicTask, IntervalSchedule, CrontabSchedule
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from .models import TaskDefinition, TaskInstance, TaskSchedule, TaskLog, TaskStatus
from .serializers import (
    TaskDefinitionSerializer, TaskInstanceSerializer, 
    TaskInstanceCreateSerializer, TaskScheduleSerializer,
    TaskControlSerializer, ScheduleConfigSerializer
)
from .tasks import execute_task, send_task_update


class DashboardView(TemplateView):
    """Main dashboard view for task management"""
    template_name = 'taskmanager/dashboard.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Task statistics
        context['task_stats'] = {
            'total': TaskInstance.objects.count(),
            'running': TaskInstance.objects.filter(status=TaskStatus.RUNNING).count(),
            'pending': TaskInstance.objects.filter(status=TaskStatus.PENDING).count(),
            'completed': TaskInstance.objects.filter(status=TaskStatus.COMPLETED).count(),
            'failed': TaskInstance.objects.filter(status=TaskStatus.FAILED).count(),
        }
        
        # Recent tasks
        context['recent_tasks'] = TaskInstance.objects.select_related(
            'task_definition'
        ).order_by('-created_at')[:20]
        
        # Available task definitions
        context['task_definitions'] = TaskDefinition.objects.filter(is_active=True)
        
        # Active schedules
        context['active_schedules'] = TaskSchedule.objects.filter(is_active=True)
        
        return context


class TaskDefinitionViewSet(viewsets.ModelViewSet):
    """ViewSet for managing task definitions"""
    queryset = TaskDefinition.objects.all()
    serializer_class = TaskDefinitionSerializer
    permission_classes = [IsAuthenticated]


class TaskInstanceViewSet(viewsets.ModelViewSet):
    """ViewSet for managing task instances"""
    queryset = TaskInstance.objects.select_related('task_definition').order_by('-created_at')
    serializer_class = TaskInstanceSerializer
    permission_classes = [IsAuthenticated]
    
    def get_serializer_class(self):
        if self.action == 'create':
            return TaskInstanceCreateSerializer
        return TaskInstanceSerializer
    
    def perform_create(self, serializer):
        instance = serializer.save(created_by=self.request.user)
        
        # If not scheduled, start immediately
        if not instance.scheduled_at:
            self._start_task(instance)
    
    def _start_task(self, task_instance):
        """Start a task instance"""
        result = execute_task.apply_async(
            args=[str(task_instance.id)],
            kwargs=task_instance.params,
            priority=task_instance.priority
        )
        task_instance.celery_task_id = result.id
        task_instance.status = TaskStatus.PENDING
        task_instance.save()
    
    @action(detail=True, methods=['post'])
    def start(self, request, pk=None):
        """Start a pending or stopped task"""
        task = self.get_object()
        
        if task.status in [TaskStatus.RUNNING]:
            return Response(
                {'error': 'Task is already running'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Clear any revocation flag
        cache.delete(f'task_revoked_{task.id}')
        
        # Reset task state
        task.status = TaskStatus.PENDING
        task.progress = 0
        task.error_message = ''
        task.traceback = ''
        task.started_at = None
        task.completed_at = None
        task.save()
        
        self._start_task(task)
        
        return Response({
            'status': 'started',
            'task_id': str(task.id),
            'celery_task_id': task.celery_task_id
        })
    
    @action(detail=True, methods=['post'])
    def stop(self, request, pk=None):
        """Stop a running task"""
        task = self.get_object()
        
        if task.status != TaskStatus.RUNNING:
            return Response(
                {'error': 'Task is not running'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Set revocation flag
        cache.set(f'task_revoked_{task.id}', True, timeout=3600)
        
        # Revoke Celery task
        if task.celery_task_id:
            current_app.control.revoke(task.celery_task_id, terminate=True)
        
        task.status = TaskStatus.STOPPED
        task.completed_at = timezone.now()
        task.save()
        
        # Send WebSocket update
        send_task_update(str(task.id), {
            'status': TaskStatus.STOPPED,
            'completed_at': task.completed_at.isoformat()
        })
        
        return Response({
            'status': 'stopped',
            'task_id': str(task.id)
        })
    
    @action(detail=True, methods=['post'])
    def restart(self, request, pk=None):
        """Restart a completed, failed, or stopped task"""
        task = self.get_object()
        
        if task.status == TaskStatus.RUNNING:
            return Response(
                {'error': 'Task is currently running'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Reset task
        cache.delete(f'task_revoked_{task.id}')
        task.status = TaskStatus.PENDING
        task.progress = 0
        task.error_message = ''
        task.traceback = ''
        task.started_at = None
        task.completed_at = None
        task.retry_count = 0
        task.result = None
        task.save()
        
        self._start_task(task)
        
        return Response({
            'status': 'restarted',
            'task_id': str(task.id)
        })
    
    @action(detail=True, methods=['get'])
    def logs(self, request, pk=None):
        """Get task logs"""
        task = self.get_object()
        logs = task.logs.order_by('-timestamp')[:100]
        
        return Response([
            {
                'id': log.id,
                'level': log.level,
                'message': log.message,
                'extra_data': log.extra_data,
                'timestamp': log.timestamp.isoformat()
            }
            for log in logs
        ])
    
    @action(detail=True, methods=['get'])
    def status(self, request, pk=None):
        """Get detailed task status"""
        task = self.get_object()
        
        # Get Celery task status if available
        celery_status = None
        if task.celery_task_id:
            result = AsyncResult(task.celery_task_id)
            celery_status = {
                'state': result.state,
                'info': str(result.info) if result.info else None
            }
        
        return Response({
            'task_id': str(task.id),
            'status': task.status,
            'progress': task.progress,
            'progress_message': task.progress_message,
            'current_step': task.current_step,
            'total_steps': task.total_steps,
            'started_at': task.started_at.isoformat() if task.started_at else None,
            'completed_at': task.completed_at.isoformat() if task.completed_at else None,
            'duration': task.duration,
            'celery_status': celery_status,
            'result': task.result,
            'error_message': task.error_message
        })
    
    @action(detail=False, methods=['get'])
    def stats(self, request):
        """Get overall task statistics"""
        total = TaskInstance.objects.count()
        
        status_counts = TaskInstance.objects.values('status').annotate(count=Count('id'))
        status_dict = {item['status']: item['count'] for item in status_counts}
        
        # Calculate average duration for completed tasks
        avg_duration = TaskInstance.objects.filter(
            status=TaskStatus.COMPLETED,
            started_at__isnull=False,
            completed_at__isnull=False
        ).extra(
            select={'duration': 'EXTRACT(EPOCH FROM (completed_at - started_at))'}
        ).aggregate(avg=Avg('duration'))
        
        return Response({
            'total': total,
            'by_status': status_dict,
            'average_duration_seconds': avg_duration.get('avg')
        })


class TaskScheduleViewSet(viewsets.ModelViewSet):
    """ViewSet for managing task schedules"""
    queryset = TaskSchedule.objects.select_related('task_definition').order_by('-created_at')
    serializer_class = TaskScheduleSerializer
    permission_classes = [IsAuthenticated]
    
    def perform_create(self, serializer):
        schedule = serializer.save(created_by=self.request.user)
        self._create_periodic_task(schedule)
    
    def perform_update(self, serializer):
        schedule = serializer.save()
        self._update_periodic_task(schedule)
    
    def perform_destroy(self, instance):
        if instance.periodic_task:
            instance.periodic_task.delete()
        instance.delete()
    
    def _create_periodic_task(self, schedule):
        """Create a Celery Beat periodic task"""
        if schedule.interval_seconds:
            # Create interval schedule
            interval, _ = IntervalSchedule.objects.get_or_create(
                every=schedule.interval_seconds,
                period=IntervalSchedule.SECONDS
            )
            periodic_task = PeriodicTask.objects.create(
                name=f'schedule_{schedule.id}_{schedule.name}',
                task='taskmanager.execute_scheduled_task',
                interval=interval,
                args=json.dumps([str(schedule.id)]),
                enabled=schedule.is_active
            )
        else:
            # Create crontab schedule
            crontab, _ = CrontabSchedule.objects.get_or_create(
                minute=schedule.cron_minute,
                hour=schedule.cron_hour,
                day_of_week=schedule.cron_day_of_week,
                day_of_month=schedule.cron_day_of_month,
                month_of_year=schedule.cron_month
            )
            periodic_task = PeriodicTask.objects.create(
                name=f'schedule_{schedule.id}_{schedule.name}',
                task='taskmanager.execute_scheduled_task',
                crontab=crontab,
                args=json.dumps([str(schedule.id)]),
                enabled=schedule.is_active
            )
        
        schedule.periodic_task = periodic_task
        schedule.save()
    
    def _update_periodic_task(self, schedule):
        """Update an existing Celery Beat periodic task"""
        if schedule.periodic_task:
            schedule.periodic_task.enabled = schedule.is_active
            schedule.periodic_task.save()
    
    @action(detail=True, methods=['post'])
    def toggle(self, request, pk=None):
        """Toggle schedule active state"""
        schedule = self.get_object()
        schedule.is_active = not schedule.is_active
        schedule.save()
        
        if schedule.periodic_task:
            schedule.periodic_task.enabled = schedule.is_active
            schedule.periodic_task.save()
        
        return Response({
            'id': schedule.id,
            'is_active': schedule.is_active
        })
    
    @action(detail=True, methods=['post'])
    def run_now(self, request, pk=None):
        """Run the scheduled task immediately"""
        schedule = self.get_object()
        
        # Create a new task instance
        task_instance = TaskInstance.objects.create(
            task_definition=schedule.task_definition,
            params=schedule.params,
            priority=schedule.priority,
            created_by=request.user
        )
        
        # Start the task
        result = execute_task.apply_async(
            args=[str(task_instance.id)],
            kwargs=task_instance.params,
            priority=task_instance.priority
        )
        
        task_instance.celery_task_id = result.id
        task_instance.save()
        
        schedule.last_run_at = timezone.now()
        schedule.run_count += 1
        schedule.save()
        
        return Response({
            'task_id': str(task_instance.id),
            'celery_task_id': result.id
        })


class WorkerStatusView(APIView):
    """View for checking Celery worker status"""
    permission_classes = [IsAuthenticated]
    
    def get(self, request):
        """Get status of all Celery workers"""
        inspect = current_app.control.inspect()
        
        stats = inspect.stats()
        active = inspect.active()
        scheduled = inspect.scheduled()
        reserved = inspect.reserved()
        
        workers = []
        if stats:
            for worker_name, worker_stats in stats.items():
                workers.append({
                    'name': worker_name,
                    'status': 'online',
                    'stats': worker_stats,
                    'active_tasks': len(active.get(worker_name, [])) if active else 0,
                    'scheduled_tasks': len(scheduled.get(worker_name, [])) if scheduled else 0,
                    'reserved_tasks': len(reserved.get(worker_name, [])) if reserved else 0,
                })
        
        return Response({
            'workers': workers,
            'total_workers': len(workers),
            'broker_connected': len(workers) > 0
        })


class BulkTaskControlView(APIView):
    """View for bulk task operations"""
    permission_classes = [IsAuthenticated]
    
    def post(self, request):
        """Perform bulk actions on multiple tasks"""
        action = request.data.get('action')
        task_ids = request.data.get('task_ids', [])
        
        if not action or not task_ids:
            return Response(
                {'error': 'Action and task_ids are required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        results = []
        tasks = TaskInstance.objects.filter(id__in=task_ids)
        
        for task in tasks:
            try:
                if action == 'stop':
                    if task.status == TaskStatus.RUNNING:
                        cache.set(f'task_revoked_{task.id}', True, timeout=3600)
                        if task.celery_task_id:
                            current_app.control.revoke(task.celery_task_id, terminate=True)
                        task.status = TaskStatus.STOPPED
                        task.completed_at = timezone.now()
                        task.save()
                        results.append({'task_id': str(task.id), 'status': 'stopped'})
                    else:
                        results.append({'task_id': str(task.id), 'status': 'skipped', 'reason': 'not running'})
                
                elif action == 'restart':
                    if task.status != TaskStatus.RUNNING:
                        cache.delete(f'task_revoked_{task.id}')
                        task.status = TaskStatus.PENDING
                        task.progress = 0
                        task.error_message = ''
                        task.traceback = ''
                        task.started_at = None
                        task.completed_at = None
                        task.retry_count = 0
                        task.save()
                        
                        result = execute_task.apply_async(
                            args=[str(task.id)],
                            kwargs=task.params
                        )
                        task.celery_task_id = result.id
                        task.save()
                        results.append({'task_id': str(task.id), 'status': 'restarted'})
                    else:
                        results.append({'task_id': str(task.id), 'status': 'skipped', 'reason': 'already running'})
                
                elif action == 'delete':
                    if task.status != TaskStatus.RUNNING:
                        task.delete()
                        results.append({'task_id': str(task.id), 'status': 'deleted'})
                    else:
                        results.append({'task_id': str(task.id), 'status': 'skipped', 'reason': 'task is running'})
                        
            except Exception as e:
                results.append({'task_id': str(task.id), 'status': 'error', 'error': str(e)})
        
        return Response({'results': results})


# API endpoint for quick task creation
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def quick_create_task(request):
    """Quick endpoint to create and start a task"""
    task_definition_id = request.data.get('task_definition_id')
    params = request.data.get('params', {})
    priority = request.data.get('priority', 5)
    
    try:
        task_definition = TaskDefinition.objects.get(id=task_definition_id, is_active=True)
    except TaskDefinition.DoesNotExist:
        return Response(
            {'error': 'Task definition not found or inactive'},
            status=status.HTTP_404_NOT_FOUND
        )
    
    # Merge default params with provided params
    merged_params = {**task_definition.default_params, **params}
    
    # Create task instance
    task_instance = TaskInstance.objects.create(
        task_definition=task_definition,
        params=merged_params,
        priority=priority,
        max_retries=task_definition.max_retries,
        created_by=request.user
    )
    
    # Start the task
    result = execute_task.apply_async(
        args=[str(task_instance.id)],
        kwargs=merged_params,
        priority=priority
    )
    
    task_instance.celery_task_id = result.id
    task_instance.save()
    
    return Response({
        'task_id': str(task_instance.id),
        'celery_task_id': result.id,
        'status': 'started'
    }, status=status.HTTP_201_CREATED)