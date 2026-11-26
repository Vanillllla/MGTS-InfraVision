"""Offline inference for the ТКШ and РЩ prototype."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
import torch
from torch.nn import functional as F
from torchvision import transforms as T
from torchvision.models import MobileNet_V3_Large_Weights, mobilenet_v3_large
from torchvision.ops import nms
from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor, Dinov2Model
from ultralytics import SAM
import os
import re


CABINET_TYPES = {'tksh': 'ТКШ', 'rq': 'РЩ'}
STATE_LABELS = ('normal', 'damaged')
DEFECT_LABELS = {
    'coating': 'Повреждение лакокрасочного покрытия',
    'mechanical': 'Механическое повреждение',
}
STATE_THRESHOLD = 0.40


def required_file(path: Path) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f'Файл модели отсутствует: {path}')
    return path


def padded(image):
    side = max(image.size)
    return ImageOps.pad(image, (side, side), color=(123, 117, 104))


def query_windows(tokens, size):
    width, height = size
    side = max(size)
    centers = (torch.arange(16) + 0.5) / 16
    x = (centers - (side - width) / (2 * side)) / (width / side)
    y = (centers - (side - height) / (2 * side)) / (height / side)
    valid = (y[:, None] >= 0) & (y[:, None] <= 1) & (x[None, :] >= 0) & (x[None, :] <= 1)
    # Very thin crops need a usable descriptor even when no patch center falls inside.
    if not valid.any():
        return F.normalize(tokens.flatten(0, 1).mean(dim=0, keepdim=True), dim=1)
    grid = tokens.permute(2, 0, 1)[None]
    mask = valid.float()[None, None]
    vectors = []
    for window in (3, 5, 7, 9):
        coverage = F.avg_pool2d(mask, window, stride=2)[0, 0].flatten()
        pooled = F.avg_pool2d(grid, window, stride=2)[0].flatten(1).T
        vectors.append(pooled[coverage >= 0.85])
    local = torch.cat(vectors)
    return F.normalize(local if len(local) else tokens[valid].mean(dim=0, keepdim=True), dim=1)


class CabinetDetector:
    def __init__(self, weights, device):
        self.device = device
        model_dir = weights / 'grounding-dino-tiny'
        required_file(model_dir / 'model.safetensors')
        self.processor = AutoProcessor.from_pretrained(model_dir, local_files_only=True, trust_remote_code=False)
        self.detector = AutoModelForZeroShotObjectDetection.from_pretrained(
            model_dir, local_files_only=True, use_safetensors=True, trust_remote_code=False,
        ).to(device).eval()
        # The hash-verified official SAM state dict must load in restricted mode.
        os.environ['TORCH_FORCE_WEIGHTS_ONLY_LOAD']='1'
        torch.serialization.clear_safe_globals()
        self.segmenter = SAM(str(required_file(weights / 'sam2.1_t.pt')))

    @torch.inference_mode()
    def crop_boxes(self, image):
        inputs = self.processor(images=image, text='electrical junction box.', return_tensors='pt').to(self.device)
        output = self.detector(**inputs)
        result = self.processor.post_process_grounded_object_detection(
            output, input_ids=inputs.input_ids, threshold=0.15, text_threshold=0.15,
            target_sizes=[(image.height, image.width)],
        )[0]
        # Bound pathological detections and keep the highest-scoring candidates.
        order=result['scores'].argsort(descending=True)[:16]
        result={**result,'boxes':result['boxes'][order],'scores':result['scores'][order]}
        boxes = result['boxes'].tolist()
        if not boxes:
            return []
        masks = self.segmenter.predict(image, bboxes=boxes, device=str(self.device), verbose=False)[0].masks
        if masks is None:
            return []
        contours = masks.xy
        keep = [i for i, contour in enumerate(contours[:len(boxes)]) if len(contour) >= 3]
        if not keep:
            return []
        ranked = nms(result['boxes'][keep].cpu(), result['scores'][keep].cpu(), 0.5)
        crops = []
        for index in ranked.tolist():
            xs, ys = contours[keep[index]].T
            x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
            dx, dy = 0.05 * (x1 - x0), 0.05 * (y1 - y0)
            box = (
                max(0, int(x0 - dx)), max(0, int(y0 - dy)),
                min(image.width, round(x1 + dx)), min(image.height, round(y1 + dy)),
            )
            if box[0] < box[2] and box[1] < box[3]:
                crops.append(box)
        return crops


class StateClassifier:
    def __init__(self, weights, device):
        self.device = device
        self.transform = MobileNet_V3_Large_Weights.IMAGENET1K_V2.transforms()
        self.backbone = mobilenet_v3_large(weights=None)
        checkpoint = required_file(weights / 'mobilenet_v3_large-5c1a4163.pth')
        self.backbone.load_state_dict(torch.serialization.load(checkpoint, map_location='cpu', weights_only=True))
        self.backbone.to(device).eval()
        self.heads = {}
        for kind in CABINET_TYPES:
            checkpoint = torch.serialization.load(required_file(weights / f'{kind}_state.pt'), map_location='cpu', weights_only=True)
            if checkpoint['kind'] != kind or checkpoint['encoder'] != 'mobilenet_v3_large':
                raise ValueError(f'Неподходящие веса классификатора {kind}')
            head = torch.nn.Linear(960, len(STATE_LABELS))
            head.load_state_dict(checkpoint['state_dict'])
            self.heads[kind] = head.to(device).eval()

    @torch.inference_mode()
    def predict_batch(self, images, kinds):
        if len(images)!=len(kinds): raise ValueError('State batch mismatch')
        if not images: return []
        tensors=[]
        for image,kind in zip(images,kinds):
            image=image.copy()
            image.thumbnail((1600,1600),Image.Resampling.LANCZOS)
            tensors.append(self.transform(padded(image) if kind=='tksh' else image))
        batch=torch.stack(tensors).to(self.device)
        features=F.normalize(self.backbone.avgpool(self.backbone.features(batch)).flatten(1))
        out=[None]*len(images)
        for kind in CABINET_TYPES:
            indices=[i for i,k in enumerate(kinds) if k==kind]
            if indices:
                scores=self.heads[kind](features[indices]).softmax(dim=1).tolist()
                for i,values in zip(indices,scores):out[i]=dict(zip(STATE_LABELS,values,strict=True))
        return out

    def predict(self,image,kind):
        return self.predict_batch([image],[kind])[0]


class DefectSearch:
    def __init__(self, weights, device):
        self.device = device
        path = weights / 'dinov2-small'
        required_file(path / 'model.safetensors')
        self.model = Dinov2Model.from_pretrained(path, local_files_only=True, use_safetensors=True).to(device).eval()
        self.transform = T.Compose([
            T.Resize((224, 224), antialias=True),
            T.ToTensor(),
            T.Normalize((.485, .456, .406), (.229, .224, .225)),
        ])
        self.banks = torch.serialization.load(required_file(weights / 'defect_references.pt'), map_location='cpu', weights_only=True)
        for kind in CABINET_TYPES:
            bank = self.banks[kind]
            if not isinstance(bank['vectors'],torch.Tensor) or not 1<=len(bank['examples'])<=10000 or bank['vectors'].shape != (len(bank['examples']), 384) or not bank['vectors'].is_floating_point() or not torch.isfinite(bank['vectors']).all():
                raise ValueError(f'Неверная размерность банка {kind}')

    @torch.inference_mode()
    def search(self, image, kind):
        batch = self.transform(padded(image))[None].to(self.device)
        tokens = self.model(batch).last_hidden_state[0, 1:].cpu().reshape(16, 16, 384)
        local = query_windows(tokens, image.size)
        bank = self.banks[kind]
        scores = (local @ bank['vectors'].T).max(dim=0).values
        matched, groups = [], set()
        for idx in scores.argsort(descending=True).tolist():
            ref = bank['examples'][idx]
            if ref['group'] in groups:
                continue
            groups.add(ref['group'])
            matched.append({'id': ref['id'], 'defect': ref['defect'], 'score': float(scores[idx])})
            if len(matched) == 3:
                break
        labels = {match['defect'] for match in matched}
        hint = labels.pop() if len(matched) == 3 and len(labels) == 1 else None
        return hint, matched


@dataclass(frozen=True)
class Result:
    state: str
    probabilities: dict[str, float]
    defect_hint: str | None
    examples: list[dict]
    box: tuple[int, int, int, int] | None

    @property
    def status(self):
        return 0 if self.probabilities.get('normal', 0) >= STATE_THRESHOLD else 1

    @property
    def damage(self):
        return DEFECT_LABELS.get(self.defect_hint) if self.status != 0 else None


class SupplierRuntime:
    def __init__(self, weights, device='auto'):
        if tuple(int(x) for x in re.match(r'(\d+)\.(\d+)',torch.__version__).groups()) < (2,8):
            raise RuntimeError('PyTorch >= 2.8 required for restricted weight loading')
        if not re.fullmatch(r'auto|cpu|cuda(?::[0-9]+)?',device):
            raise ValueError('Device must be auto, cpu or cuda[:index]')
        torch.serialization.clear_safe_globals()
        if device == 'auto':
            device = 'cuda:0' if torch.cuda.is_available() else 'cpu'
        device = torch.device(device)
        self.detector = CabinetDetector(weights, device)
        self.classifier = StateClassifier(weights, device)
        self.search = DefectSearch(weights, device)

    @torch.inference_mode()
    def analyze_batch(self, images, kinds):
        if len(images)!=len(kinds): raise ValueError('Runtime batch mismatch')
        output=[Result('review',{},None,[],None) for _ in images]
        active=[]
        for i,(image,kind) in enumerate(zip(images,kinds)):
            if kind not in CABINET_TYPES: continue
            boxes=self.detector.crop_boxes(image)
            if not boxes: continue
            box=boxes[0]
            stream=BytesIO();image.crop(box).save(stream,'JPEG',quality=95)
            with Image.open(stream) as saved: crop=saved.convert('RGB')
            active.append((i,kind,box,crop))
        probabilities=self.classifier.predict_batch(
            [crop if kind=='tksh' else images[i] for i,kind,box,crop in active],
            [kind for _,kind,_,_ in active])
        for (i,kind,box,crop),scores in zip(active,probabilities):
            state=max(scores,key=scores.get)
            hint,examples=self.search.search(crop,kind) if state=='damaged' else (None,[])
            output[i]=Result(state,scores,hint,examples,box)
        return output

    def analyze(self,image,kind):
        return self.analyze_batch([image],[kind])[0]
