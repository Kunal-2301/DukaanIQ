"""Grant or remove a platform role (DukaanIQ staff). The user must already have registered.

uv run python -m app.platform.cli grant  you@company.in super_admin
uv run python -m app.platform.cli revoke you@company.in
"""

from __future__ import annotations

import sys

from app.core.config import get_settings
from app.core.db import Database
from app.platform.service import PLATFORM_ROLES, grant_platform_role


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "grant" and argv[2] in PLATFORM_ROLES:
        email, role = argv[1], argv[2]
    elif len(argv) == 2 and argv[0] == "revoke":
        email, role = argv[1], None
    else:
        sys.stderr.write(__doc__ or "")
        return 2
    db = Database(get_settings().database_url, pool_size=1)
    with db.system_session() as s:
        u = grant_platform_role(s, email, role)
        sys.stdout.write(f"{u.email}: platform_role={u.platform_role}\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
