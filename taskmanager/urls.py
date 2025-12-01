# taskmanager/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

router = DefaultRouter()
router.register(r'definitions', views.TaskDefinitionViewSet, basename='task-definition')
router.register(r'instances', views.TaskInstanceViewSet, basename='task-instance')
router.register(r'schedules', views.TaskScheduleViewSet, basename='task-schedule')

urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('api/', include(router.urls)),
    path('api/workers/', views.WorkerStatusView.as_view(), name='worker-status'),
    path('api/bulk/', views.BulkTaskControlView.as_view(), name='bulk-control'),
    path('api/quick-create/', views.quick_create_task, name='quick-create'),
]