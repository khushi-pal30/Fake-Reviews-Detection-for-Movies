from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('review', '0010_movie_tmdb_id'),
    ]

    operations = [
        migrations.AlterField(
            model_name='review',
            name='review',
            field=models.TextField(null=True),
        ),
        migrations.AddField(
            model_name='review',
            name='confidence',
            field=models.FloatField(blank=True, null=True),
        ),
    ]