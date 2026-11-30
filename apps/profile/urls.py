from django.urls import path
from . import views

urlpatterns = [
    path("profile/", views.profile, name="profile"),
    # Public, read-only profiles. Usernames never contain "/".
    path("u/", views.user_search, name="user_search"),
    path("u/<str:username>/", views.public_profile, name="public_profile"),
]
