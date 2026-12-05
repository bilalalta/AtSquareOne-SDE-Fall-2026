import logging
import signal
from datetime import timedelta
from threading import Event

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from api.email_backends import validate_ses_configuration
from api.email_service import PermanentEmailDeliveryError
from api.models import ReminderDeliveryActivation
from api.reminder_delivery import BATCH_SIZE, DeliveryWindow, logger, process_cycle


MEMORY_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'


def _integer_setting(name, minimum, maximum):
    raw = getattr(settings, name)
    try:
        value = int(raw)
    except (ValueError, TypeError):
        value = None
    if type(raw) not in (str, int) or value is None or not minimum <= value <= maximum:
        raise CommandError(f'{name} must be an integer from {minimum} through {maximum}.')
    return value


def _enabled():
    value = str(settings.REMINDER_WORKER_ENABLED).lower()
    if value not in ('true', 'false'):
        raise CommandError('REMINDER_WORKER_ENABLED must be true or false.')
    return value == 'true'


def _check_migrations():
    if connection.vendor != 'postgresql':
        raise CommandError('The reminder worker requires PostgreSQL.')
    executor = MigrationExecutor(connection)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise CommandError('Apply Django migrations before starting the reminder worker.')


def _check_actual_backend():
    local_backends = (
        'api.email_service.DisabledEmailBackend',
        'django.core.mail.backends.console.EmailBackend',
        MEMORY_BACKEND,
    )
    if settings.EMAIL_BACKEND in local_backends or settings.EMAIL_BACKEND not in settings.REMINDER_ACTUAL_EMAIL_BACKENDS:
        raise CommandError('Actual reminder delivery requires a supported external email backend.')


class Command(BaseCommand):
    help = 'Process scheduled application reminder emails using durable PostgreSQL delivery claims.'

    def add_arguments(self, parser):
        action = parser.add_mutually_exclusive_group()
        action.add_argument('--once', action='store_true', help='Process one bounded polling cycle.')
        action.add_argument('--check', action='store_true', help='Check configuration and migration readiness.')
        action.add_argument('--activate', action='store_true', help='Persist the initial actual delivery cutoff.')
        parser.add_argument('--simulate', action='store_true', help='Use in-memory delivery in isolated Django tests.')

    def handle(self, *args, **options):
        enabled = _enabled()
        poll = _integer_setting('REMINDER_WORKER_POLL_SECONDS', 1, 3600)
        catchup_days = _integer_setting('REMINDER_WORKER_CATCHUP_DAYS', 1, 30)
        simulate = options['simulate']
        if simulate and (
            not settings.REMINDER_WORKER_ALLOW_SIMULATION or settings.EMAIL_BACKEND != MEMORY_BACKEND
            or not options['once']
        ):
            raise CommandError('Simulation requires an isolated Django test with in-memory delivery and --once.')

        if not enabled and not options['check'] and not options['activate']:
            self.stdout.write('Reminder worker disabled.')
            return
        if not enabled and options['activate']:
            raise CommandError('Enable the worker and configure actual delivery before activation.')

        try:
            _check_migrations()
            if enabled and not simulate:
                _check_actual_backend()
            if settings.EMAIL_BACKEND == 'api.email_backends.SESV2EmailBackend':
                try:
                    validate_ses_configuration()
                except PermanentEmailDeliveryError as exc:
                    raise CommandError(str(exc)) from None
            if options['activate']:
                activation, created = ReminderDeliveryActivation.objects.get_or_create(
                    pk=1, defaults={'activated_at': timezone.now},
                )
                result = 'created' if created else 'already exists'
                self.stdout.write(f'Actual reminder activation {result} at {activation.activated_at.isoformat()}.')
                return
            cutoff = None
            if not simulate:
                cutoff = ReminderDeliveryActivation.objects.values_list('activated_at', flat=True).first()
        except DatabaseError as exc:
            raise CommandError(f'Reminder worker database readiness check failed ({type(exc).__name__}).') from None

        readiness = 'activated' if cutoff else 'awaiting activation'
        mode = 'simulated' if simulate else 'actual'
        config = (
            f'enabled={str(enabled).lower()} mode={mode} poll_seconds={poll} '
            f'catchup_days={catchup_days} batch_size={BATCH_SIZE} activation={readiness}'
        )
        if options['check']:
            self.stdout.write(f'Reminder worker configuration valid {config}')
            return
        if not simulate and cutoff is None:
            raise CommandError('Actual reminder delivery is awaiting explicit activation.')

        window = DeliveryWindow(cutoff, timedelta(days=catchup_days), simulated=simulate)
        self.run_worker(window, poll, once=options['once'], config=config)

    def run_worker(self, window, poll, *, once, config):
        stopping = Event()
        previous_handlers = {}
        handler = logging.StreamHandler(self.stderr)
        previous_level, previous_propagation = logger.level, logger.propagate
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False

        def request_stop(signum, frame):
            stopping.set()

        try:
            if not once:
                for signum in (signal.SIGTERM, signal.SIGINT):
                    previous_handlers[signum] = signal.signal(signum, request_stop)
            self.stdout.write(f'Reminder worker starting {config}')
            while not stopping.is_set():
                close_old_connections()
                try:
                    counts = process_cycle(window, stopping=stopping.is_set)
                except DatabaseError as exc:
                    message = f'Reminder worker database operation failed ({type(exc).__name__}).'
                    if once:
                        raise CommandError(message) from None
                    logger.error(message)
                else:
                    if once or counts:
                        outcomes = ' '.join(f'{status}={count}' for status, count in sorted(counts.items()))
                        self.stdout.write(f'Reminder cycle complete {outcomes or "no eligible work"}')
                finally:
                    close_old_connections()
                if once:
                    break
                stopping.wait(poll)
        finally:
            for signum, previous in previous_handlers.items():
                signal.signal(signum, previous)
            logger.removeHandler(handler)
            logger.setLevel(previous_level)
            logger.propagate = previous_propagation
            self.stdout.write('Reminder worker stopped.')
