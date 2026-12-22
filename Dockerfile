FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .
COPY par.json .
COPY public ./public

ENV PORT=3000 \
    SCORES_FILE=/data/scores.json

# результаты игроков хранятся в томе /data (переживает пересборку контейнера)
VOLUME ["/data"]

EXPOSE 3000

CMD ["python", "server.py"]