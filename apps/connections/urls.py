from django.urls import path
from . import views

urlpatterns = [
    path("connections/", views.connections_page, name="connections"),
    path(
        "connections/<str:action>/<str:username>/",
        views.connection_action,
        name="connection_action",
    ),
]
