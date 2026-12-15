"""SR Manager: local XML and OCR. No paid services, no document uploads."""
import base64,csv,hashlib,io,json,os,re,secrets,shutil,subprocess,tempfile,webbrowser
from decimal import Decimal, InvalidOperation
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from xml.etree import ElementTree as ET
ROOT=Path(__file__).resolve().parent; PORT=8766; TOKEN=secrets.token_urlsafe(24)
def tess():
    return shutil.which('tesseract') or next((str(p) for p in [Path(os.getenv('ProgramFiles','C:/Program Files'))/'Tesseract-OCR/tesseract.exe',Path(os.getenv('LOCALAPPDATA','C:/'))/'Programs/Tesseract-OCR/tesseract.exe'] if p.is_file()),None)
def available():
    try:
        import cv2,numpy
        return bool(tess())
    except ImportError:return False
def valid_ean(s):
    return bool(re.fullmatch(r'\d{8}|\d{12}|\d{13}|\d{14}',s or '')) and (10-sum(int(c)*(3 if i%2==0 else 1) for i,c in enumerate(reversed(s[:-1])))%10)%10==int(s[-1])
def decimal(s):
    try:
        v=Decimal(str(s));return float(v) if v.is_finite() else None
    except (InvalidOperation,ValueError):return None
def unit(s):
    s=(s or '').strip().upper();return {'PZ':'PZ','PCE':'PZ','PCS':'PZ','PEZZI':'PZ','PEZZO':'PZ','NR':'PZ','N':'PZ','BUC':'PZ','KG':'KG','KGM':'KG','CHILOGRAMMI':'KG','L':'L','LT':'L','LTR':'L','LITRI':'L'}.get(s)
def row(**kw):
    return dict(name='',ean='',qty=None,unit=None,vat=None,total=None,pack=None,expiry=None,lot=None,note='',printed=None,tax=None,**{})|kw
def xml_extract(data):
    if re.search(br'<!\s*(DOCTYPE|ENTITY)',data,re.I) or b'\x00' in data:raise ValueError('XML non supportato: usa un file FatturaPA UTF-8 senza DTD.')
    try:root=ET.fromstring(data)
    except ET.ParseError:raise ValueError('XML non valido. Usa il file originale FatturaPA, non P7M.')
    for e in root.iter():e.tag=e.tag.split('}')[-1]
    bodies=root.findall('FatturaElettronicaBody'); h=root.find('FatturaElettronicaHeader/CedentePrestatore/DatiAnagrafici/Anagrafica')
    if h is None or len(bodies)!=1:raise ValueError('Serve una fattura FatturaPA con un solo corpo. File multipli o P7M non supportati.')
    supplier=h.findtext('Denominazione') or ' '.join(filter(None,[h.findtext('Nome'),h.findtext('Cognome')]))
    body=bodies[0]; doc=body.find('DatiGenerali/DatiGeneraliDocumento'); goods=body.find('DatiBeniServizi')
    if doc is None or goods is None:raise ValueError('Intestazione o righe mancanti.')
    if doc.findtext('TipoDocumento') not in ('TD01','TD02','TD03','TD06','TD24','TD25'):raise ValueError('Tipo documento non gestito: note di credito, integrazioni e altri documenti richiedono gestione separata.')
    if doc.findtext('Divisa')!='EUR':raise ValueError('Valuta non EUR: importazione bloccata.')
    lines=[];warnings=[]
    for l in goods.findall('DettaglioLinee'):
        name=l.findtext('Descrizione') or ''; qty=decimal(l.findtext('Quantita'));total=decimal(l.findtext('PrezzoTotale'));vat=decimal(l.findtext('AliquotaIVA'));um=unit(l.findtext('UnitaMisura')); notes=[]
        if total is not None and total<0:raise ValueError('Righe negative o sconti separati: controllare manualmente prima di importare.')
        if qty is None or um is None:notes.append('Quantità o unità assente/non riconosciuta: verificare.')
        codes=[]
        for c in l.findall('CodiceArticolo'):
            kind=(c.findtext('CodiceTipo') or '').upper().replace('-',''); value=(c.findtext('CodiceValore') or '').strip()
            if any(k in kind for k in ('EAN','GTIN','UPC')) and valid_ean(value):codes.append(value)
        codes=list(set(codes));ean=codes[0] if len(codes)==1 else ''
        if len(codes)>1:notes.append('Più codici EAN/GTIN: scegliere quello della confezione venduta.')
        lines.append(row(name=name,ean=ean,qty=qty,unit=um,vat=vat,total=total,note=' '.join(notes),printed=None))
    if not lines:raise ValueError('Nessuna riga prodotto trovata.')
    for v in set(l['vat'] for l in lines):
        if v is None:continue
        subt=[l['total'] for l in lines if l['vat']==v]
        summary=[decimal(r.findtext('ImponibileImporto')) for r in goods.findall('DatiRiepilogo') if decimal(r.findtext('AliquotaIVA'))==v]
        if summary and all(x is not None for x in subt+summary) and abs(sum(subt)-sum(summary))>.03:warnings.append(f'IVA {v:g}%: imponibili righe e riepilogo diversi (spese/sconti/arrotondamenti da verificare).')
    return dict(supplier=supplier,number=doc.findtext('Numero'),date=doc.findtext('Data'),page=1,pages=1,lines=lines,warnings=warnings,barcodes=[],method='XML')
def ocr(image,psm,whitelist=None):
    import cv2
    exe=tess(); args=[exe]; lang='eng'
    td=ROOT/'tessdata'
    if all((td/(l+'.traineddata')).is_file() for l in ('ita','ron','eng')):args+=['--tessdata-dir',str(td)];lang='ita+ron+eng'
    with tempfile.TemporaryDirectory() as d:
        f=Path(d)/'image.png';cv2.imwrite(str(f),image)
        p=subprocess.run(args+[str(f),'stdout','-l',('eng' if whitelist else lang),'--psm',str(psm)]+(['-c','tessedit_char_whitelist='+whitelist] if whitelist else [])+['tsv'],capture_output=True,timeout=100)
        if p.returncode:raise ValueError('Tesseract non riesce a leggere la foto. Esegui INSTALLA_OCR.bat.')
        out=[]
        for r in csv.DictReader(io.StringIO(p.stdout.decode('utf-8','replace')),delimiter='\t'):
            if r.get('text','').strip() and r['level']=='5':
                out.append(dict(t=r['text'],x=int(r['left'])+int(r['width'])/2,y=int(r['top'])+int(r['height'])/2,c=float(r['conf']),line=(r['block_num'],r['par_num'],r['line_num'])))
        return out
def grouped(words):
    lines={}
    for w in words:lines.setdefault(w['line'],[]).append(w)
    return '\n'.join(' '.join(w['t'] for w in ws) for ws in lines.values())
def numcell(ws):
    # Strictly accept a single printed number. Do not repair ambiguous OCR digits.
    candidates=[]
    for w in ws:
        s=w['t'].strip('|:;,.')
        if re.fullmatch(r'\d+(?:[.,]\d+)?',s):candidates.append((s,w['c']))
    if len(candidates)!=1 or candidates[0][1]<40:return None
    return decimal(candidates[0][0].replace(',','.'))
def iso(s):
    from datetime import date
    try:d,m,y=map(int,re.split(r'[./-]',s));return date(y,m,d).isoformat()
    except Exception:return None
def header(text):
    n=re.search(r'Serie\s*[:.]?\s*([A-Z0-9]+)\s+Numero\s*[:.]?\s*([A-Z0-9/-]+)',text,re.I)
    d=re.search(r'\bData\s*[:.]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})',text,re.I)
    s=re.search(r'Fornitore\s*[:.]?\s*([^\n]+)',text,re.I)
    p=re.search(r'Pagina\s*(\d+)\s*/\s*(\d+)',text,re.I)
    return dict(supplier=s.group(1).strip() if s else '',number=' '.join(n.groups()) if n else '',date=iso(d.group(1)) if d else None,page=int(p.group(1)) if p else None,pages=int(p.group(2)) if p else None)
def photo_extract(data):
    if not available():raise ValueError('OCR non installato. Esegui INSTALLA_OCR.bat una sola volta. XML funziona anche senza OCR.')
    import cv2,numpy as np
    from itertools import groupby
    im=cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_GRAYSCALE)
    if im is None:raise ValueError('Foto non leggibile.')
    if max(im.shape)>2400:im=cv2.resize(im,None,fx=2400/max(im.shape),fy=2400/max(im.shape),interpolation=cv2.INTER_AREA)
    H,W=im.shape; warnings=['OCR locale: confrontare ogni riga con l’originale. I codici a barre decodificati non sono automaticamente EAN di vendita.']
    result=dict(supplier='',number='',date=None,page=None,pages=None,lines=[],warnings=warnings,barcodes=[],method='OCR')
    # Locate the eight-column ruled table used by Rom Est Food. If geometry is uncertain, do not guess.
    b=cv2.adaptiveThreshold(im,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,31,12)
    v=cv2.morphologyEx(b,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(35,H//22))))
    cs,_=cv2.findContours(v,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    rects=[cv2.boundingRect(c) for c in cs];rects=[r for r in rects if r[3]>H*.25 and r[2]<W*.035]
    groups=[]
    for r in rects:
        g=[q for q in rects if abs(q[1]-r[1])<H*.035 and abs(q[3]-r[3])<H*.07];groups.append(g)
    g=sorted(max(groups,key=len,default=[]),key=lambda r:r[0])
    # Decode barcodes locally, but never silently attach a logistics code to a product.
    try:
        import zxingcpp
        result['barcodes']=sorted(set(x.text for x in zxingcpp.read_barcodes(im) if valid_ean(x.text)))
    except Exception:pass
    if len(g)!=9:
        result.update(header(grouped(ocr(im,11))))
        warnings.append('Formato tabella non riconosciuto: nessuna riga ricostruita automaticamente. Usa XML oppure aggiungi le righe dalla foto.')
        return result
    left,right=g[0],g[-1]; top=int(np.median([r[1] for r in g]));bottom=int(np.median([r[1]+r[3] for r in g]));x0=left[0];x1=right[0]+right[2]
    t=im[max(0,top-5):min(H,bottom+3),x0:x1].copy(); th,tw=t.shape
    edges=[(r[0]+r[2]/2-x0) for r in g]; ratios=np.diff(edges)/tw
    if not (.30<ratios[1]<.55 and all(.035<z<.15 for z in ratios[2:])):
        result.update(header(grouped(ocr(im,11))));warnings.append('Colonne non riconosciute: usa XML o inserimento assistito.');return result
    # Header/footer OCR separate from table; only extract requested metadata.
    head=im[:max(1,top-8),:];foot=im[min(H-1,bottom+3):,:]
    result.update(header(grouped(ocr(np.vstack([head,np.full((25,W),255,np.uint8),foot]),11))))
    b=cv2.adaptiveThreshold(t,255,cv2.ADAPTIVE_THRESH_GAUSSIAN_C,cv2.THRESH_BINARY_INV,31,12)
    bv=cv2.morphologyEx(b,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(12,tw//42))))
    xa,xb=int(edges[1]+5),int(edges[2]-5)
    ys=[y for y in range(int(th*.035),th) if np.count_nonzero(bv[y,xa:xb])>(xb-xa)*.15]
    bands=[]
    for _,gg in groupby(enumerate(ys),lambda p:p[1]-p[0]):
        z=[p[1] for p in gg]
        if len(z)>max(5,tw//130):bands.append((z[0],z[-1]))
    if not bands:
        warnings.append('Separazione righe non affidabile: aggiungi le righe dalla foto o usa XML.');return result
    for a,z in bands:b[max(0,a-1):z+2,xa:xb]=0
    for k in [(max(45,tw//8),1),(1,max(45,th//8))]:
        lines=cv2.morphologyEx(b,cv2.MORPH_OPEN,cv2.getStructuringElement(cv2.MORPH_RECT,k));b=cv2.bitwise_and(b,cv2.bitwise_not(lines))
    for x in edges:b[:,max(0,int(x)-3):int(x)+4]=0
    words=ocr(cv2.resize(255-b,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC),6)
    for w in words:w['x']/=2;w['y']/=2
    # Recompose numerical cells into a clean grid. Independent numeric OCR reduces shadows and barcode interference.
    scale=max(1.0,900/tw); cellw=int(210*max(1,tw/900)); cellh=int(88*max(1,tw/900)); canvas=np.full((len(bands)*cellh,6*cellw),255,np.uint8)
    prev=int(th*.037)
    for j,(a,z) in enumerate(bands):
        for i in range(6):
            x0,x1=int(edges[i+2]+5),int(edges[i+3]-5); y0=prev+3; y1=min(a-3,prev+int(tw*.04))
            if y1<=y0 or x1<=x0:continue
            cell=t[y0:y1,x0:x1];bg=cv2.GaussianBlur(cell,(0,0),max(3,tw/100));cell=cv2.divide(cell,bg,scale=255)
            cell=cv2.resize(cell,None,fx=2,fy=2,interpolation=cv2.INTER_CUBIC);hh,ww=cell.shape
            if hh<cellh-5 and ww<cellw-5:canvas[j*cellh+5:j*cellh+5+hh,i*cellw+5:i*cellw+5+ww]=cell
        prev=z
    nw=ocr(canvas,6,'0123456789.,PZKGL'); prev=int(th*.045)
    for j,(a,z) in enumerate(bands):
        ws=[w for w in words if prev<w['y']<a+1];prev=z
        cols=[[w for w in ws if edges[i]<w['x']<edges[i+1]] for i in range(8)]
        desc=' '.join(w['t'] for w in sorted(cols[1],key=lambda w:(w['line'],w['x'])))
        desc=re.sub(r'^\W+','',desc);pack=re.search(r'(\d+)\s*/\s*BAX',desc,re.I);expiry=re.search(r'(\d{1,2}[./-]\d{1,2}[./-]\d{4})',desc);lot=re.search(r'\blot\s*[:.]?\s*(\w+)',desc,re.I)
        name=re.split(r'\b(?:lot|data exp)\s*[:.]?',desc,1,flags=re.I)[0].strip(' -:')
        nc=[[w for w in nw if j*cellh<=w['y']<(j+1)*cellh and i*cellw<=w['x']<(i+1)*cellw] for i in range(6)]
        q=numcell(nc[0]);ut=' '.join(w['t'] for w in nc[1]);u=unit(ut);vat=numcell(nc[2]);printed=numcell(nc[3]);total=numcell(nc[4]);tax=numcell(nc[5]);notes=[]
        if ut=='P2':u='PZ';notes.append('UM PZ suggerita da OCR P2: verifica.')
        if vat not in (0,4,5,10,22):vat=None
        if u=='PZ' and q is not None and q!=int(q):notes.append('Quantità pezzi non intera: verifica.');q=None
        if not name or None in (q,u,vat,printed,total,tax):notes.append('Campi OCR mancanti/incerti: confronta la foto.')
        if q and printed is not None and total is not None and abs(q*printed-total)>.00501*q+.02:notes.append('Quantità × prezzo non coincide con imponibile.')
        if vat is not None and total is not None and tax is not None and abs(total*vat/100-tax)>.021:notes.append('IVA calcolata non coincide con IVA stampata.')
        if any(w['c']<60 for w in cols[1]):notes.append('Descrizione a bassa confidenza.')
        result['lines'].append(row(name=name,qty=q,unit=u,vat=vat,total=total,printed=printed,tax=tax,pack=int(pack.group(1)) if pack else None,expiry=iso(expiry.group(1)) if expiry else None,lot=lot.group(1) if lot else None,note=' '.join(notes)))
    warnings.append(f'{len(bands)} righe candidate individuate dai separatori barcode. Controlla che non manchino righe o pagine.')
    return result
class Handler(BaseHTTPRequestHandler):
    def send(self,status,data,mime='application/json; charset=utf-8'):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(status);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data)
    def do_GET(self):
        if self.path in ('/','/index.html'):self.send(200,(ROOT/'index.html').read_text(encoding='utf-8').replace('__SR_SESSION_TOKEN__',TOKEN).encode(),'text/html; charset=utf-8')
        elif self.path=='/api/status':self.send(200,{'ready':True,'ocr':available()})
        else:self.send(404,{'error':'Non trovato'})
    def do_POST(self):
        if self.path!='/api/invoice':return self.send(404,{'error':'Non trovato'})
        if self.headers.get('X-SR-Token')!=TOKEN or self.headers.get('Origin') not in (f'http://127.0.0.1:{PORT}',f'http://localhost:{PORT}'):return self.send(403,{'error':'Ricarica la pagina locale.'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=22_000_000:raise ValueError('File troppo grande.')
            req=json.loads(self.rfile.read(n));data=base64.b64decode(req['data'],validate=True)
            if not 0<len(data)<=15_000_000:raise ValueError('File vuoto o superiore a 15 MB.')
            if req.get('mime')=='application/xml':r=xml_extract(data)
            elif data.startswith((b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n')) or (data[:4]==b'RIFF' and data[8:12]==b'WEBP'):r=photo_extract(data)
            else:raise ValueError('Usa XML, JPG, PNG o WEBP.')
            r['hash']=hashlib.sha256(data).hexdigest();self.send(200,r)
        except ValueError as e:self.send(422,{'error':str(e)})
        except Exception as e:print(type(e).__name__,str(e)[:120]);self.send(422,{'error':'Lettura locale non riuscita. Prova un file più nitido o XML.'})
if __name__=='__main__':
    server=ThreadingHTTPServer(('127.0.0.1',PORT),Handler);print(f'SR Manager: http://127.0.0.1:{PORT}/ — lascia aperta questa finestra. OCR: {available()}');webbrowser.open(f'http://127.0.0.1:{PORT}/')
    try:server.serve_forever()
    except KeyboardInterrupt:server.server_close()
