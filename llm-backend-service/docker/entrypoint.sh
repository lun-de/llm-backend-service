#!/bin/sh
set -eu

# 每次容器启动先迁移数据库；失败时 set -e 会阻止 API 带着旧表结构启动。
alembic upgrade head
# exec 让 Uvicorn 接管 PID 1，从而正确接收 Docker 停止信号。
exec "$@"
