# apps/profile/migrations/0005_avatar_storage.py
"""Profile pictures move to Supabase Storage (Increment 2).

State only: upload_to and storage live in Python, not in the database,
so this runs no SQL. The column stays varchar(100) and every stored
path is kept. Existing files are copied with
`python manage.py migrate_avatars`, which keeps their names.
"""

import apps.profile.avatars
import apps.profile.storage
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("profile", "0004_split_general_and_codebox_themes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profile",
            name="avatar",
            field=models.ImageField(
                blank=True,
                null=True,
                storage=apps.profile.storage.avatar_storage,
                upload_to=apps.profile.avatars.avatar_upload_path,
            ),
        ),
    ]
