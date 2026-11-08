FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY auth_service/ .

EXPOSE 8007

CMD ["sh", "-c", "python manage.py migrate && python manage.py runserver 0.0.0.0:8007"]