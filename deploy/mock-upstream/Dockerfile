# 只打包内网模拟上游，不带测试和任何付费服务配置。
# 由编排检查健康接口后再拉起网关引擎。
FROM python:3.14-slim
WORKDIR /mock
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
HEALTHCHECK --interval=8s --timeout=4s CMD python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:9000/healthz', timeout=3)"
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","9000"]
