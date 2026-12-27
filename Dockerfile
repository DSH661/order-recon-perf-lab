FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=ledger.settings

WORKDIR /package

COPY requirements.txt requirements-native.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . /package

EXPOSE 8000

CMD ["sh", "-c", "python initial/manage.py migrate --noinput && python initial/manage.py seed_data --seed 20260317 && python initial/manage.py serve_bench --host 0.0.0.0 --port 8000 --threads 8"]