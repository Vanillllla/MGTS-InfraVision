"""Real cabinet pipeline, lazy load once on application startup."""
from io import BytesIO
import os
from pathlib import Path
from threading import Lock
from PIL import Image
from pipeline import Pipeline, Prediction
from weight_guard import verify_weights, offline_environment

CABINET_TYPES = {'tksh':'ТКШ','rq':'РЩ','unknown':'Тип не определён'}
SUPPORTED = {'tksh','rq'}

class InfraVisionPipeline(Pipeline):
    is_mock = False
    def __init__(self, weights=None, device=None, runtime=None):
        self.weights = Path(weights or os.getenv('INFRAVISION_WEIGHTS', str(Path(__file__).parent/'weights')))
        self.device = device or os.getenv('INFRAVISION_DEVICE','auto')
        self.model = runtime
        self._load_lock = Lock()
        self._infer_lock = Lock()

    def load(self):
        with self._load_lock:
            if self.model is not None: return
            root = verify_weights(self.weights)
            offline_environment()
            from supplier_runtime import SupplierRuntime
            self.model = SupplierRuntime(root, device=self.device)

    @staticmethod
    def _kind(record):
        kind = record.get('type_code','')
        if kind == 'cabinet':
            sub = record.get('cabinet_subtype','')
            if sub in SUPPORTED: return sub
        return kind if kind in ('tksh','rq','cabinet','manhole','pole') else 'unknown'

    def predict(self, image_bytes, record):
        return self.predict_batch([image_bytes],[record])[0]

    def predict_batch(self, images, records):
        if len(images)!=len(records): raise ValueError('Batch length mismatch')
        output = [None]*len(images)
        active=[]
        for i,record in enumerate(records):
            kind = self._kind(record)
            if kind in SUPPORTED: active.append((i,kind))
            else: output[i]=Prediction(1, object_type=kind)
        if not active: return output
        self.load()
        # Bounded micro-batch; SAM itself processes one frame at a time.
        micro = max(1,min(8,int(os.getenv('INFRAVISION_MODEL_MICROBATCH','4'))))
        with self._infer_lock:
            for offset in range(0,len(active),micro):
                group=active[offset:offset+micro]; decoded=[]
                for i,_ in group:
                    with Image.open(BytesIO(images[i])) as src:
                        if src.width*src.height>16_000_000: raise ValueError('Image too large')
                        decoded.append(src.convert('RGB'))
                results=self.model.analyze_batch(decoded,[kind for _,kind in group])
                if len(results)!=len(group): raise ValueError('Runtime batch length mismatch')
                for (i,kind),im,r in zip(group,decoded,results):
                    box=None
                    if r.box:
                        x0,y0,x1,y1=r.box
                        box=dict(x_min=x0/im.width,y_min=y0/im.height,x_max=x1/im.width,y_max=y1/im.height)
                    # Status 2 only assigned by an engineer; no invented severity.
                    output[i]=Prediction(r.status,r.damage,r.probabilities,kind,None,box)
        return output
