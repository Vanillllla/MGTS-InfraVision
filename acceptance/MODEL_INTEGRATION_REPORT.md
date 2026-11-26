# Результат интеграции

23/23 автоматических тестов пройдены (18 regression + 5 новых). Реальная модель не запускалась: веса отсутствуют в поставленном ZIP.

Изменённые файлы:
- .dockerignore
- Dockerfile
- README.md
- app.py
- device_admin.py
- ingest.py
- queue_ingest.py
- requirements.txt
- store.py

Добавленные файлы:
- MODEL_INTEGRATION.md
- MODEL_SOURCES.txt
- WEIGHTS.sha256
- acceptance/MODEL_INTEGRATION_TESTS.log
- model_adapter.py
- prototype_metrics.json
- requirements-ml.txt
- supplier_runtime.py
- tests/test_cabinet_integration.py
- weight_guard.py
- weights/README.txt

Неизменённых файлов: 1057. Все static/ и data/ побайтово идентичны AutoIngestion.
