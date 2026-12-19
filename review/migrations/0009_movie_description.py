from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('review', '0008_contact'),
    ]

    operations = [
        migrations.AddField(
            model_name='movie',
            name='description',
            field=models.TextField(blank=True, default=''),
        ),
    ]