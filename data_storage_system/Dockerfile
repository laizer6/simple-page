# Dockerfile for Flask Data Storage System
FROM python:3.13-slim
WORKDIR /app
COPY . /app
RUN pip install --upgrade pip && \
    pip install flask flask_sqlalchemy flask_bcrypt flask_mail flask_socketio flask-dance flask-caching
EXPOSE 5000
CMD ["python", "form/app.py"]
