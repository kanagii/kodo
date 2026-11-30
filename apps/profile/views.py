# apps/profile/views.py
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.http import require_safe

from apps.connections.services import state_between

from .avatars import ALLOWED_LABEL, MAX_AVATAR_BYTES, validate_avatar
from .models import Profile
from .stats import profile_stats
from .storage import delete_quietly

log = logging.getLogger(__name__)

VALID_STRUCTURE_KEYS = dict(Profile.FAVORITE_STRUCTURE_CHOICES).keys()


def _card_context(owner, profile_obj, viewer):
    """What the shared profile card shows. Public fields only: never email,
    settings, themes or anything from the user's traces besides counts."""
    return {
        "card_user": owner,
        "card_profile": profile_obj,
        "favorite_label": (
            dict(Profile.FAVORITE_STRUCTURE_CHOICES).get(profile_obj.favorite_structure, "")
            if profile_obj.favorite_structure else ""
        ),
        "stats": profile_stats(owner, profile_obj.favorite_structure),
        "is_owner": viewer.is_authenticated and viewer.pk == owner.pk,
    }


@login_required
def profile(request):
    """Your own profile: the public card, then controls only you can use.
    Every change below acts on request.user, never on a user from the URL."""
    profile_obj, _ = Profile.objects.get_or_create(user=request.user)

    if request.method == "POST":
        if "remove_avatar" in request.POST:
            if profile_obj.avatar:
                old_name = profile_obj.avatar.name
                profile_obj.avatar = None
                profile_obj.save(update_fields=["avatar"])
                delete_quietly(Profile._meta.get_field("avatar").storage, old_name)
            messages.success(request, "Profile picture removed.")
            return redirect("profile")

        elif "upload_avatar" in request.POST:
            try:
                avatar_file = validate_avatar(request.FILES.get("avatar"))
            except ValidationError as exc:
                messages.error(request, exc.messages[0])
                return redirect("profile")

            old_name = profile_obj.avatar.name if profile_obj.avatar else ""
            try:
                # Uploads first; the profile row only changes if that worked.
                profile_obj.avatar.save(avatar_file.name, avatar_file, save=False)
            except Exception as exc:  # noqa: BLE001 - storage or network failure
                log.exception("Avatar upload failed for user %s", request.user.pk)
                message = "Couldn't upload your picture right now, so your old one is unchanged. Try again in a moment."
                if settings.DEBUG:  # local development only: show Supabase's answer
                    message += f" (Details: {exc}. Run: python manage.py check_avatar_storage)"
                messages.error(request, message)
                return redirect("profile")

            profile_obj.save(update_fields=["avatar"])
            delete_quietly(profile_obj.avatar.storage, old_name)
            messages.success(request, "Profile picture updated.")
            return redirect("profile")

        elif "save_profile" in request.POST:
            bio = request.POST.get("bio", "").strip()[:140]
            favorite_structure = request.POST.get("favorite_structure", "")
            if favorite_structure not in VALID_STRUCTURE_KEYS:
                favorite_structure = ""
            profile_obj.bio = bio
            profile_obj.favorite_structure = favorite_structure
            profile_obj.save(update_fields=["bio", "favorite_structure"])
            messages.success(request, "Profile updated.")
            return redirect("profile")

    context = _card_context(request.user, profile_obj, request.user)
    context.update({
        "profile_obj": profile_obj,
        "avatar_max_mb": MAX_AVATAR_BYTES // (1024 * 1024),
        "avatar_formats": ALLOWED_LABEL,
    })
    return render(request, "profile/profile.html", context)


@login_required
@require_safe
def public_profile(request, username):
    """Read-only profile of any active user. GET/HEAD only (POST gets 405),
    so nothing here can change the profile being viewed."""
    owner = (
        User.objects.filter(username__iexact=username, is_active=True)
        .select_related("profile")
        .first()
    )
    if owner is None:
        return render(request, "profile/not_found.html", {"username": username}, status=404)

    try:
        profile_obj = owner.profile
    except Profile.DoesNotExist:
        profile_obj = Profile(user=owner)  # unsaved defaults; viewing never writes

    context = _card_context(owner, profile_obj, request.user)
    # The connect button on someone else's card (connections/_action.html).
    context["connection_state"] = "" if context["is_owner"] else state_between(request.user, owner)
    return render(request, "profile/public.html", context)


@login_required
@require_safe
def user_search(request):
    """Old people search (/u/?q=). Searching now lives on the Connections
    page; this keeps old links and bookmarks working."""
    query = request.GET.get("q", "").strip()[:150]
    url = reverse("connections")
    return redirect(f"{url}?{urlencode({'q': query})}" if query else url)
