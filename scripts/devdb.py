"""Local PostgreSQL for development and tests, from the pixeltable-pgserver package.

usage: devdb.py start | stop | psql [psql arguments]

`start` is safe to repeat. Data lives in ~/.local/share/vinreview, reachable only through a unix
socket in a directory other users cannot enter, so the roles need no real password here.
"""

import fcntl
import os
import subprocess
import sys
from pathlib import Path

import pixeltable_pgserver

BIN = Path(pixeltable_pgserver.__file__).parent / "pginstall/bin"
ROLES = Path(__file__).resolve().parent.parent / "deploy/roles.sql"
DATA = Path(os.environ.get("VINREVIEW_DATA", Path.home() / ".local/share/vinreview"))
CLUSTER, SOCKET = DATA / "pg", DATA / "run"
CONNECT = ["-h", str(SOCKET), "-U", "postgres"]


def run(tool: str, *args: str, **options) -> subprocess.CompletedProcess:
    return subprocess.run([BIN / tool, *args], check=True, text=True, stdout=subprocess.PIPE, **options)


def psql(sql: str) -> str:
    return run("psql", *CONNECT, "-d", "postgres", "-qAt", "-v", "ON_ERROR_STOP=1", "-c", sql).stdout.strip()


def is_running() -> bool:
    return subprocess.run([BIN / "pg_ctl", "status", "-D", CLUSTER], capture_output=True).returncode == 0


def start() -> None:
    for folder in (DATA, SOCKET):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(DATA / "devdb.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not (CLUSTER / "PG_VERSION").exists():
            run(
                "initdb",
                "-D",
                str(CLUSTER),
                "-U",
                "postgres",
                "--auth=trust",
                "--encoding=UTF8",
                "--locale=C.UTF-8",
            )
            with open(CLUSTER / "postgresql.conf", "a") as conf:
                conf.write(f"listen_addresses = ''\nunix_socket_directories = '{SOCKET}'\n")
        if not is_running():
            # DEVNULL: the server would otherwise hold this process's output pipe open.
            subprocess.run(
                [BIN / "pg_ctl", "start", "-w", "-D", CLUSTER, "-l", DATA / "postgres.log"],
                check=True,
                stdout=subprocess.DEVNULL,
                close_fds=True,
            )
        if not psql("SELECT 1 FROM pg_roles WHERE rolname = 'vinreview_app'"):
            passwords = {"DB_OWNER_PASSWORD": "dev", "DB_PASSWORD": "dev"}
            run(
                "psql",
                *CONNECT,
                "-d",
                "postgres",
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-f",
                str(ROLES),
                env=os.environ | passwords,
            )
            psql("ALTER ROLE vinreview_owner CREATEDB")


def main(command: str = "start", *args: str) -> None:
    if command == "start":
        start()
        print(f"PostgreSQL is running. Socket directory: {SOCKET}")
    elif command == "stop":
        run("pg_ctl", "stop", "-D", str(CLUSTER), "-m", "fast")
    elif command == "psql":
        os.execv(BIN / "psql", [str(BIN / "psql"), *CONNECT, "-d", "vinreview", *args])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(*sys.argv[1:])
