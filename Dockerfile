FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY payflow payflow
COPY db db
RUN useradd --system --uid 10001 --create-home payflow
USER payflow
