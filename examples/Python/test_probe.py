"""Offline checks. No pywin32 import, AutoCAD launch, document or filesystem I/O."""
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch
import probe


class ProbeTests(unittest.TestCase):
    def app(self, count=0, version='24.3s', idle=True):
        return Obj(GetAcadState=lambda: Obj(IsQuiescent=idle), Version=version,
                   Documents=Obj(Count=count, Add=Mock()))

    def test_no_active_document(self):
        app = self.app()
        self.assertIsNone(probe.probe(app)['drawing'])
        app.Documents.Add.assert_not_called()

    def test_status_is_read_only(self):
        app = self.app(1)
        app.ActiveDocument = Obj(Name='demo', ReadOnly=True, ModelSpace=Obj(Count=3),
                                 Layers=Obj(Count=2), GetVariable=lambda key: 4)
        self.assertEqual(probe.probe(app)['model_count'], 3)
        app.Documents.Add.assert_not_called()

    def test_refuse_wrong_versions_or_busy(self):
        for app in (self.app(version='24.2'), self.app(version='24.30'), self.app(idle=False)):
            with self.assertRaises(RuntimeError):
                probe.probe(app, True)
            app.Documents.Add.assert_not_called()

    def test_reject_bad_xy(self):
        for values in ((), (1, 2), (1, 2, 3, 4, 5)):
            with self.assertRaises(ValueError):
                probe.flat_xy(*values)

    def test_add_failure_does_not_target_active_drawing(self):
        app = self.app(1)
        app.Documents.Add.side_effect = RuntimeError('no template')
        with self.assertRaisesRegex(RuntimeError, 'no template'):
            probe.probe(app, True)

    @patch.object(probe, 'doubles', tuple)
    def test_new_drawing_and_readback(self):
        app = self.app(1)
        items = {}
        ms = Obj(Count=0)

        def add(*coords):
            ms.Count += 1
            h = str(ms.Count)
            items[h] = Obj(Handle=h, coords=coords)
            return items[h]

        ms.AddLine = ms.AddCircle = ms.AddLightWeightPolyline = add
        layer = Obj(Name='KB24_COM', Lock=False, Freeze=False, LayerOn=True)
        app.Documents.Add.return_value = Obj(Name='fresh', Active=True, ReadOnly=False,
            ModelSpace=ms, Layers=Obj(Add=lambda name: layer), ElevationModelSpace=0.0,
            HandleToObject=items.__getitem__)
        self.assertEqual(probe.probe(app, True)['handles'], ['1', '2', '3'])
        self.assertEqual(len(items['3'].coords[0]), 8)
        self.assertTrue(items['3'].Closed)


if __name__ == '__main__':
    unittest.main()
