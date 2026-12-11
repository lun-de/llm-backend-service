FROM python:3.12.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --create-home app

COPY pyproject.toml README.md alembic.ini ./

# 先根据项目元数据安装运行时依赖，让依赖层只在 pyproject.toml 变化时失效。
# 这样修改 app 或 migrations 后重新构建，不会再次下载全部 Python 依赖。
RUN python -c 'import tomllib; data = tomllib.load(open("pyproject.toml", "rb")); print("\n".join(data["project"]["dependencies"]))' \
        > /tmp/runtime-requirements.txt \
    && pip install --upgrade pip \
    && pip install -r /tmp/runtime-requirements.txt

COPY app ./app
COPY config ./config
COPY data/rag_evaluation ./data/rag_evaluation
COPY migrations ./migrations
COPY docker/entrypoint.sh /usr/local/bin/entrypoint

RUN pip install --no-deps . && chmod +x /usr/local/bin/entrypoint \
    && mkdir -p /app/data/documents && chown -R app:app /app

USER app
EXPOSE 8000
ENTRYPOINT ["entrypoint"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
