"""Generate private per-host credentials before any port is opened."""
import base64
import os
from pathlib import Path
import re
import secrets
import sys

root = Path(sys.argv[1])
host = sys.argv[2]
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host):
    sys.exit("Укажите имя или IPv4 сервера.")
os.umask(0o077)
values = {key: secrets.token_hex(16) for key in ("BOOK_PASS","BOOK_ID","BOOK_SECRET","DB_PASS","VIK_PASS")}
values["HOST"] = host
(root.parent / "credentials").write_text("".join(f"{k}={v}\n" for k,v in values.items()))
(root / "provision").write_text("".join(f"export {k}={v}\n" for k,v in values.items() if k != "VIK_PASS"))
(root / "bookstack/.env").write_text(f"""APP_KEY=base64:{base64.b64encode(secrets.token_bytes(32)).decode()}
APP_URL=http://{host}:8086
APP_LANG=ru
DB_HOST=localhost
DB_SOCKET=/var/lib/mysql-ipc/db.sock
DB_DATABASE=bookstack
DB_USERNAME=books
DB_PASSWORD={values['DB_PASS']}
MAIL_DRIVER=log
""")
vik = root / "var/lib/vikunja"
vik.mkdir()
(vik / "setup.env").write_text(f"VIK_PASS={values['VIK_PASS']}\n")
(vik / "config.yml").write_text(f"""service:
  publicurl: 'http://{host}:3456/'
  enableregistration: false
  JWTSecret: '{secrets.token_hex(32)}'
  rootpath: '/var/lib/vikunja'
database:
  type: sqlite
  path: '/var/lib/vikunja/vikunja.db'
""")
for path in [vik,*vik.iterdir()]:
    os.chown(path,65534,65534)
