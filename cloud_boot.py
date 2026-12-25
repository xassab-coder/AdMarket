"""Start on a dedicated Linux volume. Never load Python modules from the data directory."""

import os
import stat
import sys
from pathlib import Path

os.umask(0o077)
mount = Path("/data")
if not any(
    line.split()[4] == "/data" for line in Path("/proc/self/mountinfo").read_text().splitlines()
):
    sys.exit("Подключите постоянный том в /data. Запуск на временном диске запрещён.")
if os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "/data").rstrip("/") != "/data":
    sys.exit("Проверьте точку монтирования Railway Volume. Нужен /data.")
if os.geteuid() == 0:
    # Railway mounts the volume as root. Do not recurse into user data.
    os.chown(mount, 10001, 10001, follow_symlinks=False)
    mount.chmod(0o700)
    # CLI uploads may belong to root. Adopt only the two offline snapshot files
    # at the volume root, using open descriptors and rejecting links and devices.
    if (
        os.getenv("REQUIRE_EXISTING_DB") == "yes"
        and Path(os.getenv("DATA_DIR") or "/data") == mount
    ):
        for name in ("admarket.db", "network.key"):
            try:
                fd = os.open(mount / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    sys.exit("Недопустимый файл на томе.")
                os.fchmod(fd, 0o600)
                os.fchown(fd, 10001, 10001)
            finally:
                os.close(fd)
    os.setgroups([])
    os.setgid(10001)
    os.setuid(10001)
os.environ["ADMARKET_CLOUD"] = "1"
os.environ["HOME"] = "/tmp"
os.execvp(sys.argv[1], sys.argv[1:])
