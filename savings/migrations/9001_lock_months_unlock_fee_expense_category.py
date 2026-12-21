import os

from django.db import migrations, models


def _unlock_date_migration():
    """
    The migration that added Transaction.unlock_date. This one runs right after
    it. It is found by its content, so adding newer migrations later can never
    create a loop.
    """
    folder = os.path.dirname(os.path.abspath(__file__))
    this_file = os.path.splitext(os.path.basename(__file__))[0]

    for name in sorted(os.listdir(folder)):

        if not name.endswith(".py") or name[:-3] == this_file or name.startswith("__"):
            continue

        with open(os.path.join(folder, name), encoding="utf-8") as handle:
            text = handle.read()

        if 'name="unlock_date"' in text and 'model_name="transaction"' in text:
            return name[:-3]

    raise RuntimeError("The migration that adds Transaction.unlock_date was not found.")


class Migration(migrations.Migration):

    dependencies = [
        ("savings", _unlock_date_migration()),
    ]

    operations = [
        migrations.AddField(
            model_name="transaction",
            name="lock_months",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="transaction",
            name="txn_type",
            field=models.CharField(
                choices=[
                    ("deposit", "Deposit"),
                    ("saving", "Saving"),
                    ("loan", "Loan"),
                    ("withdraw", "Withdraw"),
                    ("expense", "Expense"),
                    ("salary", "Salary"),
                    ("unlock_fee", "Unlock fee"),
                ],
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name="expense",
            name="category",
            field=models.CharField(blank=True, default="", max_length=50),
        ),
    ]
