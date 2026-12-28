FROM docker.io/library/python:3.13-slim
RUN pip install --no-cache-dir requests
COPY main.py /app/main.py
ENTRYPOINT ["python", "-u", "/app/main.py"]
CMD ["serve"]
