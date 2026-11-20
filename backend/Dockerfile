FROM python:3.12-slim

WORKDIR /app
COPY backend/requirements.txt backend/requirements-ml.txt backend/
RUN pip install --no-cache-dir -r backend/requirements.txt -r backend/requirements-ml.txt

COPY backend backend
COPY frontend frontend

WORKDIR /app/backend
EXPOSE 8000
# один воркер: кеш матрицы эмбеддингов (режим array) живёт в памяти процесса
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
