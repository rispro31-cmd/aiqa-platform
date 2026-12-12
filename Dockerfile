# AIQA web app. Works on Hugging Face Spaces (Docker), Render, Railway, Fly.io or any Docker host.
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git util-linux \
    && rm -rf /var/lib/apt/lists/*

# run as an unprivileged user (Hugging Face Spaces expects uid 1000)
RUN useradd -m -u 1000 user
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user qa_platform ./qa_platform
COPY --chown=user demo_project ./demo_project

USER user
ENV HOME=/home/user \
    AIQA_DATA=/home/user/runs \
    AIQA_PUBLIC=1 \
    HOST=0.0.0.0 \
    PORT=7860 \
    PYTHONUNBUFFERED=1

EXPOSE 7860
HEALTHCHECK CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz')"
CMD ["python", "-m", "qa_platform.web"]
