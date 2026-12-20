#!/bin/sh
# Flyway 只接受空库或完整迁移历史，不能与首次 Alembic 建表交错。
# 控制面探活也检查了 MySQL 和 Redis，超时后退出让编排记录故障。
set -eu
python - <<'PY'
import os
import time
from urllib.request import urlopen
for attempt in range(60):
    try:
        with urlopen(os.environ["GW_CONTROL_URL"].rstrip("/") + "/healthz", timeout=3) as r:
            if r.status == 200:
                break
    except OSError:
        pass
    time.sleep(2)
else:
    raise SystemExit("control-plane health check timed out")
PY
alembic upgrade head
exec uvicorn gateway.app:app --host 0.0.0.0 --port 8000 --workers "${GW_UVICORN_WORKERS:-1}"
