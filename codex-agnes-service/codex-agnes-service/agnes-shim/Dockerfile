FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir flask==3.1.1 httpx==0.28.1

COPY agnes_shim.py .
ENV SHIM_PORT=4001
EXPOSE 4001

CMD ["python", "agnes_shim.py"]
