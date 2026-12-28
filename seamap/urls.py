from django.urls import path

from . import views

app_name = 'seamap'

urlpatterns = [
    path('operations/sea/', views.page, name='map'),
    path('operations/sea/layers/', views.layers, name='layers'),
    path('operations/sea/water/', views.water, name='water'),
    path('operations/sea/days/', views.days, name='days'),
    path('operations/sea/days/csv/', views.days_csv, name='days_csv'),
    path('operations/sea/history/', views.history, name='history'),
    path('operations/sea/history/fill/', views.history_fill, name='history_fill'),
    path('operations/sea/history/csv/', views.history_csv, name='history_csv'),
    path('operations/sea/tile/<slug:key>/<int:number>/<int:zoom>/<int:x>/<int:y>.png', views.tile, name='tile'),
    path('operations/sea/base/<int:zoom>/<int:x>/<int:y>.png', views.base, name='base'),
]
