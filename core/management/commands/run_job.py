from django.core.management.base import BaseCommand, CommandError

from core import jobs


class Command(BaseCommand):
    help = "Führt einen Scheduler-Job sofort aus: " + ", ".join(jobs.JOBS)

    def add_arguments(self, parser):
        parser.add_argument("name", choices=list(jobs.JOBS))

    def handle(self, *args, name, **opts):
        if not jobs.run_job(name):
            raise CommandError(jobs.JobRun.objects.get(name=name).message)
        self.stdout.write(self.style.SUCCESS(f"{name}: {jobs.JobRun.objects.get(name=name).message}"))
