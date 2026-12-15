"""One-time free dependency setup. Internet required only for installation."""
import sys,subprocess,shutil,urllib.request
from pathlib import Path
from server import tess
root=Path(__file__).resolve().parent
try:
    if not tess():
        if not shutil.which('winget'):raise RuntimeError('Installa Tesseract OCR per Windows, poi riavvia questo file. https://github.com/UB-Mannheim/tesseract/wiki')
        subprocess.check_call(['winget','install','--id','UB-Mannheim.TesseractOCR','--exact','--accept-package-agreements','--accept-source-agreements'])
    subprocess.check_call([sys.executable,'-m','pip','install','opencv-python-headless','zxing-cpp'])
    td=root/'tessdata';td.mkdir(exist_ok=True)
    for lang in ['eng','ita','ron']:
        f=td/(lang+'.traineddata')
        if not f.exists():
            tmp=f.with_suffix('.tmp'); print('Scarico dizionario',lang)
            urllib.request.urlretrieve('https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/'+f.name,tmp);tmp.replace(f)
    print('Installazione completata. Apri AVVIA_SR.bat. Nessuna chiave API richiesta.')
except Exception as e:
    print('Installazione non completata:',e);sys.exit(1)
