"""AutoCAD 2024 ActiveX: attach only; read status or draw in a NEW, unsaved document."""
import argparse
import json
import math
import re
import sys

PROGID = 'AutoCAD.Application.24.3'


def doubles(values):
    from win32com.client import VARIANT
    import pythoncom
    data = tuple(float(x) for x in values)
    if not all(math.isfinite(x) for x in data):
        raise ValueError('Non-finite coordinate')
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, data)


def point(x, y, z=0.0):
    return doubles((x, y, z))


def flat_xy(*values):
    if len(values) < 4 or len(values) % 2:
        raise ValueError('Expected at least two OCS coordinate pairs')
    return doubles(values)


def probe(app, draw_new=False):
    state = app.GetAcadState()
    version = str(app.Version)
    if not re.match(r'^24\.3(?!\d)', version):
        raise RuntimeError('Expected AutoCAD 2024 (24.3), got ' + version)
    if not state.IsQuiescent:
        raise RuntimeError('AutoCAD busy; finish the current command or dialog first')
    docs = app.Documents
    result = {'version': version, 'documents_before': int(docs.Count), 'drawing': None}
    if not draw_new:
        if result['documents_before']:
            doc = app.ActiveDocument
            result.update(drawing=doc.Name, read_only=bool(doc.ReadOnly),
                          model_count=int(doc.ModelSpace.Count), layers=int(doc.Layers.Count),
                          insunits=doc.GetVariable('INSUNITS'))
        return result
    # Never fall back to ActiveDocument if Add fails. No Save, Close or Quit.
    doc = docs.Add()
    if doc.ReadOnly or not doc.Active or not state.IsQuiescent:
        raise RuntimeError('New document not writable/active/idle; inspect it manually')
    ms = doc.ModelSpace
    before = int(ms.Count)
    layer = doc.Layers.Add('KB24_COM')
    if layer.Lock or layer.Freeze or not layer.LayerOn:
        raise RuntimeError('Demo layer unavailable; inspect the new document')
    if abs(float(doc.ElevationModelSpace)) > 1e-9:
        raise RuntimeError('Use a zero-elevation template for this 2D example')
    handles = []

    def remember(entity):
        entity.Layer = layer.Name
        handles.append(str(entity.Handle))
        return entity

    remember(ms.AddLine(point(0, 0), point(100, 0)))
    remember(ms.AddCircle(point(30, 25), 10.0))
    rect = remember(ms.AddLightWeightPolyline(flat_xy(0, 5, 100, 5, 100, 50, 0, 50)))
    rect.Closed = True
    if not doc.Active or not rect.Closed or int(ms.Count) != before + 3:
        raise RuntimeError('Unexpected active document, polyline or entity count')
    if len(set(handles)) != 3 or any(str(doc.HandleToObject(h).Layer) != layer.Name for h in handles):
        raise RuntimeError('Handle/layer readback failed')
    result.update(drawing=doc.Name, layer=layer.Name, handles=handles, added=3, saved=False)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--draw-new', action='store_true', help='create and leave open one unsaved test drawing')
    args = parser.parse_args()
    try:
        import pythoncom
        from win32com.client import GetActiveObject
    except ImportError as exc:
        print('pywin32 required in this interpreter: ' + str(exc), file=sys.stderr)
        return 2
    try:
        pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
        try:
            data = probe(GetActiveObject(PROGID), args.draw_new)
            print(json.dumps(data, ensure_ascii=True))
        finally:
            pythoncom.CoUninitialize()
    except Exception as exc:
        print(type(exc).__name__, str(exc), file=sys.stderr)
        if args.draw_new:
            print('Inspect any newly created document for partial edits. Do not retry blindly.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
