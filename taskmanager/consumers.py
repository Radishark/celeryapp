# taskmanager/consumers.py
import json
import logging
from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from asgiref.sync import sync_to_async

logger = logging.getLogger(__name__)


class TaskProgressConsumer(AsyncWebsocketConsumer):
    """WebSocket consumer for real-time task updates"""
    async def connect(self):
        self.room_group_name = 'task_updates'
        
        # Join task updates group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )
        
        await self.accept()
        logger.info(f"WebSocket connected: {self.channel_name}")
        
        # Send initial task list
        await self.send_initial_tasks()
    
    async def disconnect(self, close_code):
        # Leave group
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )
        logger.info(f"WebSocket disconnected: {self.channel_name}")
    
    async def receive(self, text_data):
        """Handle incoming WebSocket messages"""
        try:
            data = json.loads(text_data)
            action = data.get('action')
            
            if action == 'subscribe_task':
                task_id = data.get('task_id')
                await self.subscribe_to_task(task_id)
            elif action == 'get_task_status':
                task_id = data.get('task_id')
                await self.send_task_status(task_id)
            elif action == 'get_all_tasks':
                await self.send_initial_tasks()
                
        except json.JSONDecodeError:
            await self.send(text_data=json.dumps({
                'error': 'Invalid JSON'
            }))
    
    async def task_update(self, event):
        """Handle task update messages from channel layer"""
        await self.send(text_data=json.dumps({
            'type': 'task_update',
            'task_id': event['task_id'],
            'data': event['data']
        }))
    
    async def send_initial_tasks(self):
        """Send initial list of tasks on connection"""
        tasks = await self.get_recent_tasks()
        await self.send(text_data=json.dumps({
            'type': 'initial_tasks',
            'tasks': tasks
        }))
    
    async def subscribe_to_task(self, task_id):
        """Subscribe to specific task updates"""
        task_group = f'task_{task_id}'
        await self.channel_layer.group_add(
            task_group,
            self.channel_name
        )
    
    async def send_task_status(self, task_id):
        """Send current status of a specific task"""
        task_data = await self.get_task_data(task_id)
        if task_data:
            await self.send(text_data=json.dumps({
                'type': 'task_status',
                'task_id': task_id,
                'data': task_data
            }))
    
    @database_sync_to_async
    def get_recent_tasks(self):
        """Get recent tasks from database"""
        from .models import TaskInstance
        
        tasks = TaskInstance.objects.select_related('task_definition').order_by('-created_at')[:50]
        return [
            {
                'id': str(task.id),
                'name': task.task_definition.name,
                'status': task.status,
                'progress': task.progress,
                'progress_message': task.progress_message,
                'current_step': task.current_step,
                'total_steps': task.total_steps,
                'created_at': task.created_at.isoformat(),
                'started_at': task.started_at.isoformat() if task.started_at else None,
                'completed_at': task.completed_at.isoformat() if task.completed_at else None,
            }
            for task in tasks
        ]
    
    @database_sync_to_async
    def get_task_data(self, task_id):
        """Get specific task data from database"""
        from .models import TaskInstance
        
        try:
            task = TaskInstance.objects.select_related('task_definition').get(id=task_id)
            return {
                'id': str(task.id),
                'name': task.task_definition.name,
                'status': task.status,
                'progress': task.progress,
                'progress_message': task.progress_message,
                'current_step': task.current_step,
                'total_steps': task.total_steps,
                'created_at': task.created_at.isoformat(),
                'started_at': task.started_at.isoformat() if task.started_at else None,
                'completed_at': task.completed_at.isoformat() if task.completed_at else None,
                'result': task.result,
                'error_message': task.error_message,
            }
        except TaskInstance.DoesNotExist:
            return None