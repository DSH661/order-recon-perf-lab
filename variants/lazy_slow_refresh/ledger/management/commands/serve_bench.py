from __future__ import annotations

from django.core.management.base import BaseCommand
from django.core.wsgi import get_wsgi_application


class Command(BaseCommand):
    help = "Run the WSGI app with Waitress for reproducible HTTP benchmarking."

    def add_arguments(self, parser):
        parser.add_argument("--host", default="127.0.0.1")
        parser.add_argument("--port", type=int, default=8000)
        parser.add_argument("--threads", type=int, default=8)

    def handle(self, *args, **options):
        from waitress import serve

        application = get_wsgi_application()
        host = options["host"]
        port = int(options["port"])
        threads = int(options["threads"])
        self.stdout.write(f"READY http://{host}:{port} threads={threads}", ending="\n")
        self.stdout.flush()
        serve(application, host=host, port=port, threads=threads, connection_limit=200)