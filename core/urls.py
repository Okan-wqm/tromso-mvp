from django.urls import path

from . import already, dbview, server, theme, ui, views
from .resources import PlatformSettingsResource, RoleResource, UserResource

app_name = 'core'

urlpatterns = [
    path('language/', views.set_language, name='set_language'),
    path('theme/', theme.set_theme, name='set_theme'),
    path('ui/strip/', ui.strip_view, name='ui_strip'),
    path('activity/', views.activity_log, name='activity_log'),
    path('recorded/<uuid:key>/', already.page, name='recorded'),
    path('database/', dbview.overview, name='database'),
    path('database/<slug:name>/', dbview.browse, name='database_table'),
    path('database/<slug:name>/export.csv', dbview.export, name='database_export'),
    path('administration/server/', server.server, name='server'),
    path('administration/server/now/', server.server_now, name='server_now'),
    *RoleResource.urls(),
    *UserResource.urls(),
    *PlatformSettingsResource.urls(),
]
