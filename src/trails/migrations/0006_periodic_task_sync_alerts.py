"""Read the official trail closures every three hours."""

from django.db import migrations


def register(apps, schema_editor):
    CrontabSchedule = apps.get_model('django_celery_beat', 'CrontabSchedule')
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')
    fields = {
        'minute': '20', 'hour': '*/3', 'day_of_week': '*',
        'day_of_month': '*', 'month_of_year': '*', 'timezone': 'Atlantic/Azores',
    }
    schedule = (
        CrontabSchedule.objects.filter(**fields).first()
        or CrontabSchedule.objects.create(**fields)
    )
    PeriodicTask.objects.update_or_create(
        name='trails.sync_alerts',
        defaults={'task': 'trails.sync_alerts', 'crontab': schedule, 'enabled': True},
    )


def unregister(apps, schema_editor):
    apps.get_model('django_celery_beat', 'PeriodicTask').objects.filter(
        name='trails.sync_alerts',
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ('trails', '0005_trail_status'),
        ('django_celery_beat', '__latest__'),
    ]

    operations = [migrations.RunPython(register, unregister)]
