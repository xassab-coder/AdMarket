"""Offline v2.x snapshot for a new host. No configuration or wallet keys are included."""

import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from . import database as db
from .config import Error, require


def export(destination):
    with db.exclusive():
        require(db.DB.is_file(), "Не найдена исходная база.")
        require(not destination.exists(), "Используйте новый каталог для переноса.")
        key = db.DB.parent / "network.key"
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            path = Path(tmp) / "admarket.db"
            with (
                closing(sqlite3.connect(db.DB.as_uri() + "?mode=ro", uri=True)) as src,
                closing(sqlite3.connect(path)) as copy,
            ):
                src.backup(copy, pages=128)
                require(
                    copy.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete"
                    and copy.execute("PRAGMA user_version").fetchone()[0] == 3
                    and copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    and not copy.execute("PRAGMA foreign_key_check").fetchone(),
                    "Нужна исправная база AdMarket 2.x.",
                )
                active = copy.execute(
                    "SELECT 1 FROM partners WHERE key_hash IS NOT NULL LIMIT 1"
                ).fetchone()
                require(not active or key.exists(), "Отсутствует ключ сети network.key.")
            path.chmod(0o600)
            if key.exists():
                require(
                    not key.is_symlink()
                    and key.is_file()
                    and key.stat().st_size == 32
                    and not key.stat().st_mode & 0o077,
                    "Проверьте network.key и его права.",
                )
                secret = Path(tmp) / key.name
                secret.write_bytes(key.read_bytes())
                secret.chmod(0o600)
            # Publish the directory only after checking both files.
            Path(tmp).rename(destination)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description="Снимок остановленной базы для переноса")
    parser.add_argument("destination", type=Path)
    try:
        export(parser.parse_args().destination)
    except (OSError, sqlite3.Error, Error) as exc:
        raise SystemExit(f"Перенос остановлен. {exc}") from None
    print("Снимок готов. Храните его в закрытом каталоге вне репозитория.")


if __name__ == "__main__":
    main()
