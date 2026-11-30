# apps/landing/views.py
from django.shortcuts import redirect, render

def landing(request):
    # Logged-in users skip the welcome page and go straight to their dashboard.
    if request.user.is_authenticated:
        return redirect("dashboard")
    return render(request, "landing/landing.html")
