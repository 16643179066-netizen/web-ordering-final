#!/usr/bin/env bash
set -e

# 如果你后面挂了 Render Persistent Disk，建议把磁盘挂载到 /var/data
# 然后把 DB_PATH 指向 /var/data/ordering.db
# 这里先写成：优先用 DATABASE_PATH 环境变量，否则用项目目录
export DATABASE_PATH="${DATABASE_PATH:-$(pwd)/ordering.db}"

# 启动（Render 会提供 PORT）
exec gunicorn app:app --bind 0.0.0.0:${PORT} --workers 2 --threads 4 --timeout 120
