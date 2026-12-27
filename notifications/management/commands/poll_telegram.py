import time
import uuid

from django.core.management.base import BaseCommand, CommandError

from notifications.polling import (
    PollingBusy,
    acquire_lease,
    process_update,
    release_lease,
)
from notifications.telegram import (
    TelegramError,
    call_api,
    get_updates,
    send_message,
)


class Command(BaseCommand):
    help = (
        "Получает сообщения Telegram локально через long polling. Запускайте"
        " один экземпляр."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Выполнить один цикл получения сообщений.",
        )

    def handle(self, *args, **options):
        owner = uuid.uuid4().hex
        try:
            acquire_lease(owner)
            while True:
                acquire_lease(owner)
                try:
                    webhook = call_api("getWebhookInfo")
                    break
                except TelegramError as exc:
                    if not exc.retryable or options["once"]:
                        raise
                    self.wait_retry(owner, exc, "getWebhookInfo")
            if webhook.get("url"):
                raise CommandError(
                    (
                        "У бота настроен webhook. Отключите его перед "
                        "запуском polling."
                    )
                )
            self.stdout.write(
                "Обработчик Telegram запущен. Для остановки нажмите Ctrl+C."
            )
            while True:
                offset = acquire_lease(owner)
                try:
                    updates = get_updates(offset)
                except TelegramError as exc:
                    if not exc.retryable or options["once"]:
                        raise
                    self.wait_retry(owner, exc, "getUpdates")
                    continue
                for update in updates:
                    reply = process_update(owner, update)
                    if reply:
                        try:
                            send_message(*reply)
                        except TelegramError as exc:
                            self.stderr.write(
                                "Не удалось отправить подтверждение: "
                                f"{exc.code}."
                            )
                if options["once"]:
                    break
        except PollingBusy:
            raise CommandError(
                (
                    "Обработчик уже запущен или его блокировка ещё "
                    "действует. Повторите через 90 секунд."
                )
            ) from None
        except TelegramError as exc:
            raise CommandError(
                f"Ошибка Telegram: {exc.code}. "
                "Проверьте конфигурацию и отсутствие второго обработчика."
            ) from None
        except KeyboardInterrupt:
            self.stdout.write("Обработчик остановлен.")
        finally:
            release_lease(owner)

    def wait_retry(self, owner, error, method):
        self.stderr.write(
            f"Ошибка Telegram ({method}): {error.code}. "
            "Повторная попытка позже."
        )
        # Renew the lease during long retry_after waits.
        remaining = max(5, error.retry_after)
        while remaining > 0:
            acquire_lease(owner)
            pause = min(remaining, 30)
            time.sleep(pause)
            remaining -= pause
