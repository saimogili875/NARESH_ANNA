from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_alter_group_academic_year_and_more'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='group',
            name='academic_year',
        ),
    ]
