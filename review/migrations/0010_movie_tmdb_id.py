from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('review', '0009_movie_description'),
    ]

    operations = [
        migrations.AddField(
            model_name='movie',
            name='tmdb_id',
            field=models.IntegerField(blank=True, null=True, unique=True),
        ),
    ]