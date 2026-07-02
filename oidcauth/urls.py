from django.urls import path

from . import views


app_name = "oidcauth"

urlpatterns = [
    path("login/", views.login, name="login"),
    path("callback", views.callback, name="callback"),
    path("callback/", views.callback, name="callback-slash"),
    path("logout/", views.logout, name="logout"),
]
