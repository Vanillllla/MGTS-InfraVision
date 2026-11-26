# InfraVision — интеграция ТКШ/РЩ с AutoIngestion

## Что переносить

Распакуйте итоговый ZIP. В поставленном `infravision_web.zip` **отсутствуют веса**, поэтому они не включены и в эту сборку. Скопируйте оригинальную папку `weights/`, не меняя названия файлов. Структура:

```
infravision_web/
  app.py
  model_adapter.py
  supplier_runtime.py
  weight_guard.py
  WEIGHTS.sha256
  weights/
    grounding-dino-tiny/  # config.json, model.safetensors, processor/tokenizer files
    dinov2-small/         # config.json, model.safetensors
    sam2.1_t.pt
    mobilenet_v3_large-5c1a4163.pth
    tksh_state.pt
    rq_state.pt
    defect_references.pt
```

`WEIGHTS.sha256` — 14 SHA-256 из переданной поставщиком описи CHECKSUMS.sha256. Сверка обнаруживает отсутствие/изменение файла относительно этой описи, но сама опись не является цифровой подписью производителя. Используйте только веса из проверенного источника; держите папку доступной серверу на чтение, без записи непривилегированных пользователей. Дополнительные файлы внутри HF-папок отклоняются. Не обновляйте контрольные суммы, чтобы просто обойти ошибку.

## Запуск Linux без Docker (Python 3.11, CPU)

```bash
cd infravision_web
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.0+cpu torchvision==0.23.0+cpu
python -m pip install -r requirements.txt -r requirements-ml.txt
python weight_guard.py weights
INFRAVISION_DEVICE=cpu python app.py
```

NVIDIA: вместо CPU-колёс в свежем окружении установить совместимую пару из инструкции поставщика:

```bash
python -m pip install --index-url https://download.pytorch.org/whl/cu128 torch==2.8.0+cu128 torchvision==0.23.0+cu128
python -m pip install -r requirements.txt -r requirements-ml.txt
INFRAVISION_DEVICE=cuda:0 python app.py
```

`auto` выбирает CUDA при наличии, иначе CPU. По умолчанию используется **real**. `INFRAVISION_WEIGHTS=/absolute/path/weights` задаёт другой каталог. Если обязательные веса отсутствуют или не совпадают, запуск останавливается; автоматического перехода на mock нет. Для явного демо без модели: `INFRAVISION_PIPELINE=mock python app.py` (достаточно базовых зависимостей). UI показывает демонстрационный режим. `INFRAVISION_MODEL_MICROBATCH=4` задаёт внутренний микробатч, `INFRAVISION_BATCH_SIZE=16` — размер выборки серверной очереди. При нехватке VRAM уменьшить микробатч до 1 или 2. По умолчанию веб-сервер слушает 127.0.0.1:8080. Для LAN используйте защищённый reverse proxy, `INFRAVISION_ALLOWED_HOSTS` (список точных хостов через запятую), `INFRAVISION_WEB_PASSWORD`, `INFRAVISION_REQUIRE_HTTPS=1`, корректно ограниченные forwarded headers и устройство с зарегистрированным ключом. Не выставляйте демо-режим в публичную сеть.

В Windows используйте Python 3.11+, соответствующие команды pip и `$env:INFRAVISION_DEVICE='cpu'`. SQLite должен поддерживать существующую схему STRICT и функции JSON; проверяйте версию на целевом Python. Сборка и CPU/CUDA версии из инструкции поставщика не были установлены и проверены в данном окружении.

Docker опционален (не проверен сборкой). Веса не копируются в образ; монтируются read-only. БД на отдельном томе:

```bash
docker build -t infravision-real .
docker volume create infravision-real-data
docker run --rm -p 127.0.0.1:8080:8080 \
  --mount type=volume,source=infravision-real-data,target=/app/data \
  --mount type=bind,source="$(realpath weights)",target=/app/weights,readonly \
  infravision-real
```

## Проверка и ограничение модели

`curl --fail http://127.0.0.1:8080/api/snapshot` — поле pipeline после успешного запуска: `{"name":"InfraVisionPipeline","is_mock":false}`.

Реальная модель **не определяет ТКШ против РЩ самостоятельно**. Используются метаданные маршрутизации, как в спецификации поставщика. Для старого импорта CSV:

```csv
filename,external_id,type_code,latitude,longitude,cabinet_subtype
tksh.jpg,PILOT-TKSH-001,tksh,55.75,37.62,
rq.jpg,PILOT-RQ-001,rq,55.75,37.62,
```

Для существующего `cabinet` оставить этот `type_code` и указать `cabinet_subtype=tksh` или `rq`. В старом импорте существующий тип объекта не переписывается. Preview не вызывает ML; commit анализирует валидный пакет. API полевого приёма и резервный ZIP сохраняют исходники до ACK и работают через постоянную очередь.

Полевой контракт остаётся совместимым: `POST /api/v1/observations`, `X-API-Key`, multipart `file,long,lat,compass,date,user`. Дополнительно можно передать `type_code=tksh` или `rq`. Для ZIP необязательный последний столбец `type_code` в `listing.csv` поддерживается наряду с исходными шестью столбцами. Для специализированного устройства без изменений клиента администратор может задать подсказку:

```bash
python device_admin.py type-hint DEVICE-ID tksh
# отменить:
python device_admin.py type-hint DEVICE-ID none
```

Подсказка записывается при приёме, до ML. Повторный запрос с тем же UUID и исходным содержимым не создаёт нового наблюдения; изменённый явный тип даёт конфликт. Неизвестный тип / отсутствующая подсказка -> `unknown`, статус 1, пустые вероятности, без ложной классификации. Для `pole`, `manhole`, `cabinet` без подтипа — статус проверки, без вероятностей. Не подставляйте фиксированный тип для смешанного патрульного потока.

## Алгоритм

Grounding DINO Tiny → SAM 2.1 Tiny → кроп шкафа с максимальным score → MobileNetV3 Large + отдельные головы ТКШ/РЩ → DINOv2 Small и поиск 3 эталонов при damaged. ТКШ анализируется на кропе, РЩ — на полном кадре. Порог `normal >= 0.60` даёт статус 0, иначе 1; статус 2 назначает инженер. Подсказка дефекта только при согласии трёх разных групп эталонов. Сохраняются normal/damaged, bbox в нормализованных координатах. Нейросеть не оценивает отдельную критичность, значение severity отсутствует (существующий UI использует статус как запасную оценку). Max(normal, damaged) — уверенность классификации состояния, не вероятность конкретного дефекта. Результат 1 с пустыми оценками означает необходимость ручной проверки. MobileNet обрабатывает микробатч; SAM и поиск эталонов выполняются последовательно по кадрам. Метрики из prototype_metrics.json — отчёт поставщика, не независимая оценка этой сборки.

## Безопасность и границы проверки

- Не импортирован и не запущен исходный проект поставщика; runtime адаптирован статически, тесты вызывают только собственные адаптеры с тестовым runtime.
- SHA-256 проверяется до импорта ML-библиотек. Для HF только локальные safetensors, без remote code. Для PT/PTH используется restricted loader (`weights_only=True`, CPU map), а для SAM установлен `TORCH_FORCE_WEIGHTS_ONLY_LOAD=1`, в том числе для внутренних вызовов библиотеки. Не разрешаются небезопасные глобалы. В случае несовместимых весов не отключать ограничения.
- Ограничения размера входов, распакованного ZIP, декодированных JPEG, количества кандидатов и микробатча; запрет symlink для проверяемых файлов моделей; отдельный ключ устройства, проверка смены, idempotency и атомарная очередь; защита от произвольного Host и cross-site запросов. XLSX использует defusedxml при наличии установленной зависимости.
- Не предоставляется гарантия отсутствия всех уязвимостей. Для промышленной эксплуатации нужны независимый аудит зависимостей (`pip-audit` в целевой среде, проверка лицензий), актуальные security patches, сетевое ограничение процесса модели, лимиты памяти/CPU, управление секретами, TLS, резервное копирование. Веса могут вызывать ошибки и ресурсное истощение даже в restricted режиме. Не запускайте неизвестные веса с правами администратора.
- Веб-слой, листинг, очередь, SMTP и база сохранены из AutoIngestion. Новые справочники и необязательные поля type_hint добавляются транзакционно. На диск не внесены изменения в исходную демо-БД в составе архива. Рекомендуется резервная копия рабочего data/ до первой миграции.

## Тесты

```bash
python -m pip install httpx==0.28.1
INFRAVISION_PIPELINE=mock python -m unittest discover -s tests -v
```

Режим mock нужен, чтобы старые regression tests могли импортировать app и тестировать прежнюю логику. Новые тесты отдельно внедряют `InfraVisionPipeline` с тестовым Runtime и проверяют контракты адаптера, batch, API, CSV и контрольные суммы. Реальный инференс, подлинность весов, зависимостный аудит, GPU и Docker требуют целевой проверки. Инструкции регистрации устройств/смен и SMTP в INGESTION.md.
