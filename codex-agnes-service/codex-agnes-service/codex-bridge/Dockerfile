FROM python:3.11-slim
RUN pip install --no-cache-dir flask requests
COPY bridge.py /app/bridge.py
EXPOSE 4010
CMD ["python", "/app/bridge.py"]
