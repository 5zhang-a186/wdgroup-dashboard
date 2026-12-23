# 后端镜像：Python 3.11 + FastAPI
FROM python:3.11-slim

WORKDIR /app

# 先装依赖，利用镜像层缓存
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# 生产环境用 alembic 迁移，不使用自动建表；启动前应先执行迁移
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
