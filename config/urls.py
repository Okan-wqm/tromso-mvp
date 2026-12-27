"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from core.forms import PasswordResetForm, SignInForm
from core.views import ChangePasswordView, SetPasswordView

from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('production/', views.production_home, name='production_home'),
    # The wait after wrong passwords (core.signin); Django's admin's sign-in has it too (core.admin).
    path('accounts/login/', auth_views.LoginView.as_view(authentication_form=SignInForm), name='login'),
    # Reset links go to invited people too, who have no password yet (core.forms.PasswordResetForm).
    path('accounts/password_reset/', auth_views.PasswordResetView.as_view(form_class=PasswordResetForm),
         name='password_reset'),
    # The link of an invitation or a reset mail: Django's page, in the language saved on the account it is for.
    path('accounts/reset/<uidb64>/<token>/', SetPasswordView.as_view(), name='password_reset_confirm'),
    path('accounts/password_change/', ChangePasswordView.as_view(), name='password_change'),
    path('accounts/', include('django.contrib.auth.urls')),
    path('', include('farm.urls')),
    path('', include('knowledge.urls')),
    path('messages/', include('messaging.urls')),
    path('', include('inventory.urls')),
    path('', include('reports.urls')),
    path('', include('tasks.urls')),
    path('', include('hr.urls')),
    path('', include('experiments.urls')),
    path('', include('monitoring.urls')),
    path('', include('sensors.urls')),
    path('', include('alarms.urls')),
    path('', include('core.urls')),
    path('admin/', admin.site.urls),
]

# A request that broke is said in the person's look (core.views.server_error, 500.html).
handler500 = 'core.views.server_error'
