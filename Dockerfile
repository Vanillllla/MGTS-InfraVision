FROM python:3.11-slim-trixie
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    INFRAVISION_DEVICE=cpu HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 YOLO_AUTOINSTALL=false \
    TORCH_FORCE_WEIGHTS_ONLY_LOAD=1 OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 \
    INFRAVISION_WEIGHTS=/app/weights
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0t64 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-ml.txt ./
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.8.0+cpu torchvision==0.23.0+cpu \
    && pip install --no-cache-dir -r requirements.txt -r requirements-ml.txt
RUN groupadd -g 10001 app && useradd -u 10001 -g app -m app
COPY app.py store.py ingest.py pipeline.py queue_ingest.py objects_v3.sql mail_report.py device_admin.py model_adapter.py supplier_runtime.py weight_guard.py WEIGHTS.sha256 ./
COPY static/ static/
COPY --chown=app:app data/ data/
RUN mkdir /app/weights && chmod 755 /app/weights
USER app
EXPOSE 8080
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8080"]
