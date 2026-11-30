# apps/profile/models.py
from django.contrib.auth.models import User
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver

from . import themes
from .avatars import avatar_upload_path
from .storage import avatar_storage


class Profile(models.Model):
    FAVORITE_STRUCTURE_CHOICES = [
        ("", "Not set yet"),
        ("array", "Arrays"),
        ("linked_list", "Linked Lists"),
        ("stack", "Stacks"),
        ("queue", "Queues"),
        ("tree", "Trees"),
        ("graph", "Graphs"),
    ]

    # Theme keys, labels and pairings live in apps/profile/themes.py.
    THEME_CHOICES = themes.GENERAL_THEME_CHOICES
    DEFAULT_THEME = themes.DEFAULT_GENERAL_THEME

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    bio = models.CharField(max_length=140, blank=True)
    favorite_structure = models.CharField(
        max_length=20, choices=FAVORITE_STRUCTURE_CHOICES, blank=True
    )
    # varchar(100), as in the ERD. Stores the file's path, e.g.
    # "avatars/7/3f2a....png". The file itself lives in Supabase Storage
    # (or local media/ without Supabase settings): see storage.py.
    avatar = models.ImageField(
        upload_to=avatar_upload_path,
        storage=avatar_storage,
        max_length=100,
        blank=True,
        null=True,
    )
    # General theme: colors the whole app.
    theme = models.CharField(max_length=20, choices=THEME_CHOICES, default=DEFAULT_THEME)
    # Codebox theme: colors only the code editor, picked in the Tracer.
    # Blank means "matching": the editor follows the general theme's pair.
    code_theme = models.CharField(
        max_length=20, choices=themes.CODE_THEME_CHOICES, blank=True, default=""
    )

    def __str__(self):
        return f"{self.user.username}'s profile"

    @property
    def follows_matching_code_theme(self):
        return self.code_theme not in themes.CODE_KEYS

    @property
    def active_code_theme(self):
        """The codebox theme the editor shows right now."""
        return themes.resolve_code_theme(self.theme, self.code_theme)


@receiver(post_save, sender=User)
def create_profile_for_new_user(sender, instance, created, **kwargs):
    if created:
        Profile.objects.get_or_create(user=instance)
