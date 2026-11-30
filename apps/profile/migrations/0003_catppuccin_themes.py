# apps/profile/migrations/0003_catppuccin_themes.py
"""Catppuccin becomes the default theme.

Schema: none. Changing a CharField's choices and Python-side default
only updates Django's model state; the column stays varchar(10) NOT NULL
and no SQL runs for this AlterField.

Data: existing rows are moved onto the new keys so nobody keeps a value
the app no longer knows:
    dark  -> mocha   (dark was the old default, so these users get Catppuccin)
    light -> latte   (they chose light, so they keep a light theme)
Reversing maps mocha/kodo-dark back to dark and latte/kodo-light to light.
"""
from django.db import migrations, models

FORWARD = {"dark": "mocha", "light": "latte"}
BACKWARD = {"mocha": "dark", "kodo-dark": "dark", "latte": "light", "kodo-light": "light"}


def move_to_new_themes(apps, schema_editor):
    Profile = apps.get_model("profile", "Profile")
    for old, new in FORWARD.items():
        Profile.objects.filter(theme=old).update(theme=new)


def move_back_to_old_themes(apps, schema_editor):
    Profile = apps.get_model("profile", "Profile")
    for new, old in BACKWARD.items():
        Profile.objects.filter(theme=new).update(theme=old)


class Migration(migrations.Migration):

    dependencies = [
        ("profile", "0002_avatar_theme"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profile",
            name="theme",
            field=models.CharField(
                choices=[
                    ("mocha", "Catppuccin Mocha"),
                    ("latte", "Catppuccin Latte"),
                    ("kodo-dark", "Kodo classic dark"),
                    ("kodo-light", "Kodo classic light"),
                ],
                default="mocha",
                max_length=10,
            ),
        ),
        migrations.RunPython(move_to_new_themes, move_back_to_old_themes),
    ]
