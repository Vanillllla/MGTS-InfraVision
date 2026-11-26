from contextlib import contextmanager
from pathlib import Path
import subprocess, os, sys, tempfile, time, shutil, urllib.request, io
from PIL import Image, ImageDraw

# Optional QA dependency: python -m pip install playwright
# Install test browsers with: python -m playwright install chromium firefox
import socket

PROJECT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(os.environ.get('INFRAVISION_QA_OUTPUT', 'ui-test-results')).resolve()

def launch(pw, engine):
    binary = os.environ.get(engine.upper() + '_EXECUTABLE')
    return getattr(pw, engine).launch(executable_path=binary or None)

@contextmanager
def server(stage):
    proj = Path(os.environ['INFRAVISION_BASELINE']).resolve() if stage == 'before' else PROJECT
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        data = Path(tmp) / 'data'
        shutil.copytree(proj / 'data', data)
        env = {**os.environ, 'PORT': str(port), 'INFRAVISION_DATA': str(data), 'PYTHONDONTWRITEBYTECODE':'1'}
        with open(EVIDENCE / f'server-{stage}.log', 'ab') as log:
            proc = subprocess.Popen([sys.executable,'app.py'],cwd=proj,env=env,stdout=log,stderr=log)
            try:
                client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                for _ in range(100):
                    try:
                        with client.open(url, timeout=.5): break
                    except OSError: time.sleep(.1)
                else: raise RuntimeError(f'InfraVision could not start: {log.name}')
                yield url
            finally:
                proc.terminate()
                proc.wait()

def fixture_tile():
    im=Image.new('RGB',(256,256),'#eaf0ef');d=ImageDraw.Draw(im)
    for k in range(0,257,32):
        d.line((k,0,k,256), fill='#c6d3d7',width=2)
        d.line((0,k,256,k), fill='#c6d3d7',width=2)
    d.line((0,0,256,256),fill='#f5faf8',width=6)
    buf=io.BytesIO();im.save(buf,'PNG');return buf.getvalue()
