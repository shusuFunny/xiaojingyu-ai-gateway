#!/usr/bin/env bash
# 在 Ubuntu 24.04 上以 root 手动执行，安装 Docker 并为小内存实例准备交换空间。
# 保留原有交换分区和占用端口的进程，重复运行不会清除业务数据。
set -euo pipefail
source /etc/os-release
[[ $EUID == 0 && $ID == ubuntu && $VERSION_ID == 24.04 ]] || { echo "需要 Ubuntu 24.04 和 root"; exit 1; }
cd "$(dirname "$0")/.."
mkdir -p .runtime
chmod 700 .runtime
apt-get update
apt-get install -y ca-certificates curl openssl python3 python3-httpx
if ! docker compose version >/dev/null 2>&1 || ! command -v dockerd >/dev/null; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable" > /etc/apt/sources.list.d/gateway-docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
swap=/gateway.swap
if [[ $(awk '/SwapTotal/{print $2}' /proc/meminfo) -lt 2097000 ]] && ! swapon --show=NAME --noheadings | grep -Fxq "$swap"; then
  if [[ ! -e $swap ]]; then
    (umask 077; dd if=/dev/zero of="$swap" bs=1M count=2048 status=none)
    mkswap "$swap"
  fi
  swapon "$swap"
fi
if swapon --show=NAME --noheadings | grep -Fxq "$swap" && ! grep -q "^$swap " /etc/fstab; then
  echo "$swap none swap sw 0 0" >> /etc/fstab
fi
echo 'vm.swappiness=10' > /etc/sysctl.d/90-gateway.conf
sysctl -p /etc/sysctl.d/90-gateway.conf
docker compose version
echo "请核对 80 与 443 端口占用"
ss -ltnp '( sport = :80 or sport = :443 )'
