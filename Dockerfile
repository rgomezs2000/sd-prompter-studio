FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STUDIO_DEBUG=0 \
    STUDIO_HTTPS_REDIRECT=0 \
    STUDIO_ALLOWED_HOSTS=127.0.0.1,localhost

WORKDIR /app

COPY requirements.txt requirements-prod.txt ./
RUN python -m pip install --no-cache-dir -r requirements-prod.txt

COPY . .
RUN python manage.py collectstatic --noinput

EXPOSE 8000
CMD ["gunicorn", "prompter.wsgi:application", "--bind", "0.0.0.0:8000", "--timeout", "3600"]
