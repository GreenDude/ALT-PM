from django.urls import path

from .views import dashboard_home, upload_recording_fragment


app_name = "dashboard"

urlpatterns = [
    path("", dashboard_home, name="home"),
    path("recordings/upload/", upload_recording_fragment, name="upload-recording-fragment"),
]
