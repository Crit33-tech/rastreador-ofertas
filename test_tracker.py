import json
import unittest
from pathlib import Path

import tracker

CFG = json.loads((Path(__file__).parent / "config.json").read_text(encoding="utf-8"))


def producto(precio, tarjeta=None, normal=None):
    return {"precio": precio, "tarjeta": tarjeta, "normal": normal}


class Deteccion(unittest.TestCase):
    def test_bajada_normal_es_oferta(self):
        self.assertFalse(tracker.evaluar(producto(700), {"precio": 1000}, CFG)[0])

    def test_bajada_enorme_es_posible_error(self):
        self.assertTrue(tracker.evaluar(producto(100), {"precio": 1000}, CFG)[0])

    def test_error_solo_en_precio_con_tarjeta(self):
        self.assertTrue(tracker.evaluar(producto(1000, 99), {"precio": 1000, "tarjeta": 900}, CFG)[0])

    def test_oferta_que_vuelve_no_repite(self):
        previo = tracker.actualizar(None, producto(700), "2026-12-01")
        previo = tracker.actualizar(previo, producto(1000), "2026-12-02")
        self.assertIsNone(tracker.evaluar(producto(700), previo, CFG))

    def test_producto_nuevo_solo_con_gran_descuento(self):
        self.assertIsNone(tracker.evaluar(producto(600, normal=1000), None, CFG))
        self.assertIsNotNone(tracker.evaluar(producto(300, normal=1000), None, CFG))

    def test_lee_precios_de_falabella(self):
        p = tracker.leer_producto({"skuId": "1", "prices": [
            {"type": "cmrPrice", "crossed": False, "price": ["2,999"]},
            {"type": "internetPrice", "crossed": False, "price": ["3,199"]},
            {"type": "normalPrice", "crossed": True, "price": ["7,199"]},
        ]})
        self.assertEqual((p["precio"], p["tarjeta"], p["normal"]), (3199, 2999, 7199))


if __name__ == "__main__":
    unittest.main()
