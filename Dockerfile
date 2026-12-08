FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn pydantic psycopg2-binary
COPY app/ /app/

EXPOSE 8888
CMD ["uvicorn", "web_api:app", "--host", "0.0.0.0", "--port", "8888"]