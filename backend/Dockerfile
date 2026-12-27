FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --create-home optigrid \
    && install -d -o optigrid -g optigrid /data
COPY app ./app
USER optigrid
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
