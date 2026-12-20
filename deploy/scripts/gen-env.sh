#!/usr/bin/env bash
# 首次部署为管理员、演示账号和服务生成独立随机口令，已存在的密钥决定能否解密旧渠道。
# 默认不覆盖旧文件，强制重建仅用于新库或已安排密钥迁移的环境。
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || (${1:-} != "" && $1 != --force) ]]; then exit 2; fi
if [[ -e .env.prod && ${1:-} != --force ]]; then
  echo "保留原有 .env.prod"
  exit 0
fi
tmp=$(mktemp ./.env.prod.XXXXXX)
trap 'rm -f -- "$tmp"' EXIT
for name in MYSQL_ROOT_PASSWORD GW_DB_PASSWORD GW_ADMIN_PASSWORD GW_DEMO_PASSWORD GW_INTERNAL_TOKEN; do
  value=$(openssl rand -hex 32)
  printf '%s=%s\n' "$name" "$value" >> "$tmp"
done
openssl rand -base64 32 | sed 's/^/GW_AES_KEY=/' >> "$tmp"
openssl rand -base64 48 | sed 's/^/GW_JWT_KEY=/' >> "$tmp"
cat >> "$tmp" <<'END'
GW_UVICORN_WORKERS=1
MOCK_TTFT_MS=150
MOCK_CHUNK_INTERVAL_MS=25
END
if [[ ${1:-} == --force ]]; then mv -f "$tmp" .env.prod
else ln "$tmp" .env.prod
fi
