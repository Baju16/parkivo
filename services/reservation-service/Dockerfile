FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# rezerwacje są w pamięci procesu, więc usługa nie potrzebuje katalogu na dane
RUN adduser --disabled-password --gecos "" appuser

USER appuser

EXPOSE 8102

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8102"]
