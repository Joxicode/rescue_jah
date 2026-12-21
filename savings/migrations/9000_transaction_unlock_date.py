import os
import re

from django.db import migrations, models


def _previous_migration():
    """
    The migration right before this one in the same folder (the one whose name
    sorts just below this file). Newer migrations are ignored, so this can
    never loop.
    """
    folder = os.path.dirname(os.path.abspath(__file__))
    this_file = os.path.splitext(os.path.basename(__file__))[0]

    names = sorted(
        name[:-3]
        for name in os.listdir(folder)
        if re.match(r"^\d{4}_\w+\.py$", name) and name[:-3] < this_file
    )

    return names[-1]


class Migration(migrations.Migration):

    dependencies = [
        ("savings", _previous_migration()),
    ]

    operations = [
        migrations.AddField(
            model_name="transaction",
            name="unlock_date",
            field=models.DateField(blank=True, null=True),
        ),
    ]
