"""Public ML contract. Implement Pipeline.predict to connect a real model."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from typing import Mapping


@dataclass(frozen=True)
class Prediction:
    status: int
    damage: str | None = None
    probabilities: dict[str, float] = field(default_factory=dict)
    object_type: str | None = None
    severity: int | None = None
    bbox: dict[str, float] | None = None


class Pipeline(ABC):
    """One instance per backend process; one prediction per observation."""
    is_mock = False

    @abstractmethod
    def predict(self, image_bytes: bytes, record: Mapping[str, str]) -> Prediction:
        """RGB JPEG bytes; record contains the object's metadata, not ground truth."""
        raise NotImplementedError

    def predict_batch(self, images: list[bytes], records: list[Mapping[str, str]]) -> list[Prediction]:
        """Override for native GPU batching. Default preserves single-image adapters."""
        if len(images) != len(records):
            raise ValueError("Batch length mismatch")
        return [self.predict(image, record) for image, record in zip(images, records)]


def validate_prediction(result: Prediction) -> Prediction:
    if not isinstance(result, Prediction):
        raise ValueError('Pipeline должен возвращать Prediction')
    if type(result.status) is not int or result.status not in (0, 1, 2):
        raise ValueError('status должен быть 0, 1 или 2')
    if result.damage is not None and (not isinstance(result.damage, str) or not 0 < len(result.damage) <= 4096):
        raise ValueError('damage: строка до 4096 символов или None')
    if result.status == 0 and result.damage is not None:
        raise ValueError('При status=0 damage должен быть None')
    if not isinstance(result.probabilities, dict):
        raise ValueError('probabilities должен быть словарём')
    scores = {}
    for label, value in result.probabilities.items():
        if not isinstance(label, str) or not 0 < len(label) <= 256 or type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError('probabilities: название дефекта до 256 символов и число от 0 до 1')
        scores[label] = float(value)
    if len(json.dumps(scores, ensure_ascii=False).encode('utf-8')) > 65536:
        raise ValueError('probabilities превышает лимит БД')
    if result.object_type is not None and (not isinstance(result.object_type, str) or not 0 < len(result.object_type) <= 128):
        raise ValueError('Invalid object_type')
    if result.severity is not None and (type(result.severity) is not int or result.severity not in (0, 1, 2)):
        raise ValueError('Invalid severity')
    bbox = result.bbox
    if bbox is not None:
        keys = {'x_min', 'y_min', 'x_max', 'y_max'}
        if not isinstance(bbox, dict) or set(bbox) != keys or any(type(v) not in (int,float) or not math.isfinite(v) or not 0 <= v <= 1 for v in bbox.values()) or not (bbox['x_min'] < bbox['x_max'] and bbox['y_min'] < bbox['y_max']):
            raise ValueError('Invalid normalized bbox')
    return Prediction(result.status, result.damage, scores, result.object_type, result.severity, bbox)


def reference_prediction(record: Mapping[str, str]) -> Prediction | None:
    """Optional imported labels, for replay in the mock only."""
    if record.get('status', '') == '':
        return None
    status = int(record['status'])
    damage = record.get('damage') or None
    confidence = record.get('confidence', '')
    scores = {}
    if confidence != '':
        if not damage or len(damage) > 256:
            raise ValueError('confidence требует damage до 256 символов')
        scores[damage] = float(confidence)
    return validate_prediction(Prediction(status, damage, scores))


class MockPipeline(Pipeline):
    """Deterministic synthetic predictions, or replay of explicit CSV labels.

    No neural network, no visual analysis, no calibrated probabilities.
    """
    is_mock = True
    defects = {
        'manhole': ('Коррозия крышки', 'Трещина крышки'),
        'pole': ('Поверхностная коррозия', 'Трещина опоры'),
        'cabinet': ('Коррозия корпуса', 'Повреждение дверцы'),
    }

    def __init__(self, seed: int = 42, replay_labels: bool = True):
        self.seed = seed
        self.replay_labels = replay_labels

    def predict(self, image_bytes: bytes, record: Mapping[str, str]) -> Prediction:
        if self.replay_labels:
            reference = reference_prediction(record)
            if reference is not None:
                return reference
        digest = sha256(str(self.seed).encode() + b'\0' + record.get('external_id', '').encode() + b'\0' + image_bytes).digest()
        bucket = int.from_bytes(digest[:2], 'big') % 100
        status = 0 if bucket < 60 else 1 if bucket < 85 else 2
        kind = record.get('type_code') or tuple(self.defects)[digest[3] % len(self.defects)]
        if status == 0:
            return Prediction(0, object_type=kind, severity=0)
        damage = self.defects.get(kind, ('Поверхностное повреждение', 'Механическое повреждение'))[status - 1]
        score = round(0.55 + digest[2] / 255 * 0.44, 3)
        return Prediction(status, damage, {damage: score}, kind, status)
