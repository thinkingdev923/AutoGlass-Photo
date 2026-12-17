import re
import cv2
import numpy as np
from PIL import Image, ImageOps


def load_frame(path):
    with Image.open(path) as im:
        im.draft("RGB", (1600,1200))
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1280,1280))
        return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def close_frame(frame, soft=False):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h,w = gray.shape
    edges = cv2.Canny(cv2.GaussianBlur(gray,(5,5),0),35,110)
    edges = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((5,5), np.uint8))
    contours,_ = cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    if soft:
        _,mask = cv2.threshold(gray,0,255,cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        regions,_ = cv2.findContours(mask,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
        contours = list(contours) + list(regions)
    candidates = []
    for contour in contours:
        x,y,bw,bh = cv2.boundingRect(contour)
        area = bw*bh
        if (bw < .40*w or area < .095*w*h or not 1.45 < bw/bh < 2.75
                or abs(x+bw/2-w/2) > .25*w or abs(y+bh/2-h/2) > .28*h):
            continue
        if cv2.contourArea(contour)/area > .70:
            candidates.append((area,x,y,bw,bh))
    if candidates:
        _,x,y,bw,bh = max(candidates)
        return x,y,bw,bh


def read_split_serial(frame, token, ocr):
    """Recover a partial BC serial when large blue glyphs straddle artwork."""
    h, w = frame.shape[:2]
    _, y, _, height, partial, _ = token
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    ink = cv2.inRange(hsv, (90, 75, 45), (140, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    boxes = sorted((int(x), int(top), int(bw), int(bh))
                   for x, top, bw, bh, area in stats[1:]
                   if .45*height*h <= bh <= 1.25*height*h
                   and .12*bh <= bw <= .95*bh and area >= .10*bw*bh
                   and abs(top+bh/2-(y+height/2)*h) <= .45*height*h)
    if len(boxes) <= len(partial) or not 5 <= len(boxes) <= 8:
        return partial
    gaps = [b[0]-(a[0]+a[2]) for a,b in zip(boxes,boxes[1:])]
    split = int(np.argmax(gaps))+1
    separator = gaps[split-1]
    if (min(split,len(boxes)-split) < 2 or separator < .25*np.median([b[3] for b in boxes])
            or separator < 2*max(1,np.median(gaps))):
        return partial
    # Read both sides again in separate, tight crops to exclude the emblem.
    labels = []
    for group in (boxes[:split], boxes[split:]):
        pad = max(3,round(.06*min(b[3] for b in group)))
        left = max(0,group[0][0]-pad)
        right = min(w,max(x+bw for x,_,bw,_ in group)+pad)
        top = max(0,min(b[1] for b in group)-pad)
        bottom = min(h,max(b[1]+b[3] for b in group)+pad)
        readings,_ = ocr(frame[top:bottom,left:right],use_det=False,use_cls=False)
        if not readings:
            return ""
        text, score = readings[0]
        label = text.upper().strip()
        if score < .80 or not re.fullmatch(r"[A-Z0-9]+",label) or len(label) != len(group):
            return ""
        labels.append(label)
    return "".join(labels)


def is_vin_label(words):
    markers = ("GVWR","GAWR","PNEU","MFD","INCOMPLETEVEHICLE")
    return any(any(key in word for key in markers)
               or re.fullmatch(r"(?:VIN)?[A-HJ-NPR-Z0-9]{17}",word)
               for word in words)


def pack_raw(lines):
    packed = []
    for box, text, score in lines or []:
        points = [[float(x), float(y)] for x, y in np.asarray(box)]
        packed.append([points, str(text), float(score)])
    return packed


def unpack_raw(packed):
    return [(box, text, score) for box, text, score in packed]


TURNS = {"ccw": cv2.ROTATE_90_COUNTERCLOCKWISE, "cw": cv2.ROTATE_90_CLOCKWISE}


def sideways_vin(frame, lines, ocr):
    """Read a door label once in the suggested direction, then the other way if needed."""
    from shared.orientation import other_turn, suggested_turn
    for name in (suggested_turn(lines), other_turn(suggested_turn(lines))):
        found, _ = ocr(cv2.rotate(frame, TURNS[name]), use_cls=False)
        words = [re.sub("[^A-Z0-9]", "", text.upper()) for _, text, _ in found or []]
        if is_vin_label(words):
            return True
    return False


class Reader:
    def __init__(self):
        self._ocr = None

    def ocr(self, frame, **kwargs):
        if self._ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            from shared.ocr import rapid_settings
            self._ocr = RapidOCR(**rapid_settings())
        return self._ocr(frame, **kwargs)

    def inspect(self, photo, first=False, evidence=None):
        from shared.orientation import looks_like_door_label
        from shared.readings import get_store
        frame = load_frame(photo.path)
        h,w = frame.shape[:2]
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        soft = cv2.Laplacian(gray, cv2.CV_32F).var() < 6
        rect = close_frame(frame, soft)
        store = get_store()
        cached = store.get(photo.path, "sort-photo")
        if cached is None:
            lines, _ = self.ocr(frame, use_cls=False)
            store.put(photo.path, "sort-photo", pack_raw(lines))
        else:
            lines = unpack_raw(cached)
        tokens = []
        words = []
        for box,text,score in lines or []:
            label = re.sub("[^A-Z0-9]", "", text.upper())
            words.append(label)
            pts = np.array(box)
            x,y = pts.min(axis=0)
            width,height = np.ptp(pts,axis=0)
            if len(label) in range(2,9) and score >= .55:
                tokens.append((x/w,y/h,width/w,height/h,label,float(score)))
        province = any(any(key in word for key in ("ALBERTA","COLUMBIA","BEAUTIFUL","WILDROSE"))
                       for word in words)
        vin_label = is_vin_label(words)
        # Provincial artwork can separate the left and right halves of a plate.
        joined = []
        for left in tokens:
            for right in tokens:
                x,y,bw,bh,a,conf = left
                rx,ry,rw,rh,b,rconf = right
                if (0 < rx-x and -.03 <= rx-x-bw <= .13 and
                    abs((y+bh/2)-(ry+rh/2)) <= .45*max(bh,rh)
                    and min(bh,rh) >= .55*max(bh,rh)
                    and 2 <= len(a) <= 4 and 2 <= len(b) <= 4):
                    joined.append((x,min(y,ry),rx+rw-x,max(bh,rh),a+b,min(conf,rconf)))
        plausible = [t for t in tokens+joined if 4 <= len(t[4]) <= 8 and
                     re.search("[A-Z]",t[4]) and re.search("[0-9]",t[4])]
        candidates = [t for t in plausible if t[2]>=.20 and t[3]>=.05]
        best = max(candidates,key=lambda t:t[2],default=None)
        # A crisp windshield or tailgate can also form a large rectangle.
        # Require character-scale evidence before using one to open a job.
        sizable = [t for t in tokens if t[2] >= .20 and t[3] >= .07]
        small_plate = bool(plausible and not best)
        graphic = bool(rect and not small_plate and not vin_label and len(words)<=6)
        possible_closeup = graphic and (soft or sizable or province)
        confident = best and not vin_label and (province or best[2]>=.42 or graphic)
        photo.start = bool(first or confident or possible_closeup)
        photo.name = best[4] if best and photo.start and not soft else ""
        if photo.start and not soft:
            if photo.name and len(photo.name) <= 5:
                photo.name = read_split_serial(frame, best, self.ocr)
            elif not photo.name and province and sizable:
                # OCR can include part of the emblem in a short fragment.
                # Use independent glyph crops to reconstruct the entire row.
                token = max(sizable, key=lambda t:t[3])
                candidate = read_split_serial(frame, token, self.ocr)
                if (len(candidate)>len(token[4]) and re.search("[A-Z]",candidate)
                        and re.search("[0-9]",candidate)):
                    photo.name = candidate
        if evidence is not None:
            evidence["vin"] = bool(vin_label)
            evidence["serial"] = (best[4] if best and best[5]>=.90 and
                                  best[2]>=.24 and best[3]>=.065 and not soft and not vin_label else "")
            if evidence["serial"] and not photo.start and len(evidence["serial"]) <= 5:
                evidence["serial"] = read_split_serial(frame,best,self.ocr)
            evidence["shape"] = bool(rect and not small_plate and not vin_label)
            evidence["door_label"] = looks_like_door_label(lines)
        if photo.start and not photo.name:
            photo.note = "Check opening • plate unread or uncertain"
        elif photo.start:
            photo.note = "Suggested opening • compare plate with photo"
        else:
            photo.note = "Within current job"
        return frame, lines or []


def inspect_batch(photos, progress):
    reader = Reader()
    previous_evidence = {}
    for i,p in enumerate(photos):
        evidence = {}
        frame, lines = reader.inspect(p, first=i==0, evidence=evidence)
        if (i and not evidence["vin"] and not p.start and not photos[i-1].start
                and previous_evidence["serial"] and evidence.get("door_label")):
            # A door label after a plate is sometimes photographed sideways.
            # The frame already in memory is turned; it is not opened again.
            if sideways_vin(frame, lines, reader.ocr):
                evidence["vin"] = True
        if i and evidence["vin"] and not photos[i-1].start:
            previous = photos[i-1]
            if previous_evidence["serial"] or previous_evidence["shape"]:
                previous.start = True
                previous.name = previous_evidence["serial"]
                previous.note = "Suggested opening • followed by VIN label"
        previous_evidence = evidence
        progress(i+1,len(photos),p.path.name)
