
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('savings', '0010_receipt_flags_and_password_otp'),
    ]

    operations = [
        migrations.AddField(
            model_name='passwordotp',
            name='robase_otp_id',
            field=models.CharField(
                blank=True,
                db_index=True,
                default='',
                max_length=128,
            ),
        ),
    ]
