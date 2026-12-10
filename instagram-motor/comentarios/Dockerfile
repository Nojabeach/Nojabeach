FROM python:3.12-alpine
RUN pip install --no-cache-dir "pg8000>=1.30,<2" && mkdir /data && chown nobody /data
WORKDIR /app
COPY servidor.py .
USER nobody
VOLUME /data
EXPOSE 8765
CMD ["python", "-u", "servidor.py"]
