"""Запускает тесты PostgreSQL и coverage без чтения .env и рабочих настроек."""

import argparse
import getpass
import os
import sys
import uuid
from pathlib import Path
from unittest.mock import patch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--host",
        default="localhost",
        help="Адрес PostgreSQL (по умолчанию localhost).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=5432,
        help="Порт PostgreSQL (по умолчанию 5432).",
    )
    parser.add_argument(
        "--user", help="Пользователь PostgreSQL с правом CREATEDB."
    )
    args = parser.parse_args()

    try:
        import coverage
    except ImportError:
        parser.exit(
            1,
            (
                "Сначала установите инструменты: python -m poetry "
                "--no-plugins add --group dev ruff coverage\n"
            ),
        )

    project_dir = Path(__file__).resolve().parent
    database_name = "habittracker_checks_" + uuid.uuid4().hex[:12]
    print(
        "Будет создана и после тестов удалена временная БД "
        f"test_{database_name}."
    )
    print(
        (
            "Рабочая БД HabitTracker не используется. Telegram и Redis не "
            "вызываются."
        )
    )
    username = args.user or input("Пользователь PostgreSQL: ").strip()
    if not username:
        parser.error("Необходимо указать пользователя PostgreSQL.")
    password = getpass.getpass("Пароль PostgreSQL (ввод скрыт): ")

    test_environment = {
        "DJANGO_SETTINGS_MODULE": "config.test_postgres_settings",
        "TEST_DB_NAME": database_name,
        "TEST_DB_USER": username,
        "TEST_DB_PASSWORD": password,
        "TEST_DB_HOST": args.host,
        "TEST_DB_PORT": str(args.port),
    }
    cov = coverage.Coverage(
        config_file=str(project_dir / "pyproject.toml"),
        data_file=str(project_dir / ".coverage.postgres"),
    )
    exit_code = 0
    with (
        patch.dict(os.environ, test_environment),
        patch(
            "dotenv.load_dotenv",
            side_effect=AssertionError("Загрузка .env запрещена в тестах"),
        ),
        patch(
            "dotenv.dotenv_values",
            side_effect=AssertionError("Чтение .env запрещено в тестах"),
        ),
        patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("HTTP-запросы запрещены в тестах"),
        ),
    ):
        cov.start()
        try:
            from django.core.management import execute_from_command_line

            execute_from_command_line([
                "check_postgres.py",
                "test",
                "config.test_api",
                "users",
                "habits",
                "notifications",
                "--settings=config.test_postgres_settings",
                "--verbosity=2",
            ])
        except SystemExit as exc:
            exit_code = exc.code if isinstance(exc.code, int) else 1
        finally:
            cov.stop()
            cov.save()

    cov.report()
    cov.html_report(directory=str(project_dir / "htmlcov" / "postgres"))
    cov.xml_report(outfile=str(project_dir / "coverage-postgres.xml"))
    print("HTML-отчёт: htmlcov/postgres/index.html")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
