
FROM python:3.12-slim

WORKDIR /app

# Install Python dependencies
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy this microservice
COPY notification_service/ /app/

EXPOSE 8006
