# apps/profile/migrations/0004_split_general_and_codebox_themes.py
"""Separate general (app) and codebox (editor) themes.

Schema:
  - theme:      varchar(10) -> varchar(20), so keys like "tokyo-night" fit.
                On Postgres, widening a varchar is a metadata-only change
                (no table rewrite). New choices; default becomes "kodo-dark".
  - code_theme: new varchar(20) NOT NULL, default "" (blank). Blank means
                "matching": the editor follows the general theme's pair,
                so every existing user starts on matching.

Data: Kodo Classic Dark is the default again, so the Catppuccin keys that
0003 gave existing users go back to the Kodo Classic palettes they had
before 0003 (the old "dark"/"light" were exactly those palettes):
    mocha -> kodo-dark
    latte -> kodo-light
Reversing maps them back (mocha/latte), and any theme 0003 doesn't know
falls back to mocha.
"""
from django.db import migrations, models

FORWARD = {"mocha": "kodo-dark", "latte": "kodo-light"}
OLD_KEYS = {"mocha", "latte", "kodo-dark", "kodo-light"}


def to_kodo_classic(apps, schema_editor):
    Profile = apps.get_model("profile", "Profile")
    for old, new in FORWARD.items():
        Profile.objects.filter(theme=old).update(theme=new)


def back_to_catppuccin(apps, schema_editor):
    Profile = apps.get_model("profile", "Profile")
    for old, new in FORWARD.items():
        Profile.objects.filter(theme=new).update(theme=old)
    # themes added in this migration don't exist in 0003's list
    Profile.objects.exclude(theme__in=OLD_KEYS).update(theme="mocha")


class Migration(migrations.Migration):

    dependencies = [
        ("profile", "0003_catppuccin_themes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profile",
            name="theme",
            field=models.CharField(
                choices=[
                    ("kodo-dark", "Kodo Classic Dark"),
                    ("mocha", "Catppuccin Mocha"),
                    ("macchiato", "Catppuccin Macchiato"),
                    ("frappe", "Catppuccin Frappé"),
                    ("dracula", "Dracula"),
                    ("tokyo-night", "Tokyo Night"),
                    ("ayu-mirage", "Ayu Mirage"),
                    ("one-dark", "One Dark Pro"),
                    ("nord", "Nord"),
                    ("kodo-light", "Kodo Classic Light"),
                    ("latte", "Catppuccin Latte"),
                    ("sakura", "Sakura"),
                    ("ayu-light", "Ayu Light"),
                    ("github-light", "GitHub Light"),
                ],
                default="kodo-dark",
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="code_theme",
            field=models.CharField(
                blank=True,
                choices=[
                    ("kodo", "Kodo Classic"),
                    ("kodo-light", "Kodo Classic Light"),
                    ("mocha", "Catppuccin Mocha"),
                    ("macchiato", "Catppuccin Macchiato"),
                    ("frappe", "Catppuccin Frappé"),
                    ("latte", "Catppuccin Latte"),
                    ("sakura", "Sakura"),
                    ("dracula", "Dracula"),
                    ("monokai", "Monokai"),
                    ("one-dark", "One Dark Pro"),
                    ("night-owl", "Night Owl"),
                    ("shades-purple", "Shades of Purple"),
                    ("noctis", "Noctis"),
                    ("moonlight", "Moonlight"),
                    ("panda", "Panda"),
                    ("city-lights", "City Lights"),
                    ("nord", "Nord"),
                    ("tokyo-night", "Tokyo Night"),
                    ("tokyo-storm", "Tokyo Night Storm"),
                    ("tokyo-day", "Tokyo Night Day"),
                    ("ayu-dark", "Ayu Dark"),
                    ("ayu-mirage", "Ayu Mirage"),
                    ("ayu-light", "Ayu Light"),
                    ("github-dark", "GitHub Dark"),
                    ("github-light", "GitHub Light"),
                ],
                default="",
                max_length=20,
            ),
        ),
        migrations.RunPython(to_kodo_classic, back_to_catppuccin),
    ]
