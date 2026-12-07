# The voice agent, as LiveKit Cloud builds and runs it.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --create-home --uid 10001 appuser
WORKDIR /home/appuser/app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY agent.py repo_store.py settings.py config.toml ./
USER appuser
# Bake model files (voice activity detection etc.) into the image.
RUN python agent.py download-files

CMD ["python", "agent.py", "start"]
