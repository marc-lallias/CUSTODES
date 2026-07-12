FROM python:3.11-slim

WORKDIR /app

# Install dependencies first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code.
COPY . .

ENV DASHBOARD_HOST=0.0.0.0 \
    DASHBOARD_PORT=5000

EXPOSE 5000

CMD ["python", "app.py"]
