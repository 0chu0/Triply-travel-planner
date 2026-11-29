#!/usr/bin/env bash
# ============================================================
# travel-planner PostgreSQL + pgvector 部署脚本
# 目标：Linux 服务器（CentOS / Ubuntu）
# 用法：把本工程传到服务器后，在含本脚本的目录下执行
#       sudo bash deploy_db.sh
# 数据库参数通过环境变量传入，避免把密码写进脚本或镜像。
# ============================================================
set -e

POSTGRES_PASSWORD="${POSTGRES_PASSWORD:?请先设置 POSTGRES_PASSWORD}"
POSTGRES_USER="${POSTGRES_USER:-travel_user}"
POSTGRES_DB="${POSTGRES_DB:-travel_planner_db}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"

echo "==> 创建数据持久化目录"
sudo mkdir -p /data/postgres

echo "==> 启动 PostgreSQL（含 pgvector 扩展），端口 5432"
docker run -d --name postgres \
  -e POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
  -e POSTGRES_USER="$POSTGRES_USER" \
  -e POSTGRES_DB="$POSTGRES_DB" \
  -e PGDATA=/var/lib/postgresql/data/pgdata \
  -p "$POSTGRES_PORT:5432" \
  -v /data/postgres:/var/lib/postgresql/data \
  pgvector/pgvector:pg17

echo "==> 等待容器就绪..."
sleep 5
docker ps

echo ""
echo "数据库就绪。后续步骤："
echo "  1) 构建并启动后端：  docker compose build --no-cache && docker compose up -d"
echo "  2) 初始化库表：      docker compose exec backend python scripts/init_db.py"
echo "  3) 验证：            curl http://localhost:8000/   （应返回 healthy）"
echo "  4) 前端（方案 A，用户手填 API 地址）："
echo "       docker run -d --name travel-front --restart unless-stopped -p 80:80 \\"
echo "         -v \$PWD/frontend:/usr/share/nginx/html:ro nginx:alpine"
echo "       浏览器打开 http://<服务器IP>/ ，在页面 API 地址输入框填 http://<服务器IP>:8000"
