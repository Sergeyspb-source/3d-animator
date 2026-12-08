"""Command line: `serve` (the MCP server, default), `import-token`, `check`. `--dry-run` for any of them."""

from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

from .config import load_settings
from .server import build_server, make_tools, setup_logging
from .token_store import TokenFileError, parse_pasted, redact, save_tokens


def import_token(settings) -> int:
    print("Вставьте строку из консоли boosty.to (copy(document.cookie), см. README) и нажмите Enter.")
    print("Ввод скрыт: на экране ничего не появится.")
    try:
        pasted = getpass.getpass("Куки boosty.to: ")
    except (EOFError, KeyboardInterrupt):
        print("Отменено.")
        return 1
    try:
        tokens = parse_pasted(pasted)
    except TokenFileError as exc:
        print(f"Не получилось: {exc}")
        return 1
    finally:
        pasted = ""
    if settings.dry_run:
        print("Пробный режим: строка разобрана верно, файл не записан.")
        return 0
    save_tokens(settings.auth_file, tokens)
    until = time.strftime("%Y-%m-%d %H:%M", time.localtime(tokens.expires_at)) if tokens.expires_at else "неизвестно"
    print(f"Сохранено в {settings.auth_file}. Токен действует до {until}, дальше сервер обновит его сам.")
    run = Path(__file__).resolve().parent / "run.py"
    print(f'Проверка: & "{sys.executable}" -I "{run}" check')
    return 0


def check(settings) -> int:
    tools = make_tools(settings)
    try:
        print(tools.status())
        print(tools.blog_info())
        print(tools.get_draft())
    except Exception as exc:  # noqa: BLE001
        print(f"Ошибка: {redact(exc)}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="boosty_mcp", description="MCP-сервер для своего блога на Boosty")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "import-token", "check"])
    parser.add_argument("--dry-run", action="store_true", help="фейковый Boosty в памяти, без сети и без токена")
    args = parser.parse_args(argv)
    settings = load_settings(dry_run=True if args.dry_run else None)
    setup_logging()
    if args.command == "import-token":
        return import_token(settings)
    if args.command == "check":
        return check(settings)
    build_server(settings).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
