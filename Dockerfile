FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .
COPY pipeline/ pipeline/
COPY static/ static/

# Job files live in the container's tmpfs-style temp dir and are
# aggressively deleted by the app itself; nothing is persisted.
ENV PYTHONUNBUFFERED=1

EXPOSE 8000
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000"]
