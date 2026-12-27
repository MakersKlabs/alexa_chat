"""Test unitari per classificazione e configurazione (nessuna rete)."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from alexa_interfono import audio  # noqa: E402
from alexa_interfono.config import Config  # noqa: E402
from alexa_interfono.intercom import Incoming, classify, normalize  # noqa: E402

SETTINGS = {
    "detect_messages": True,
    "detect_calls": True,
    "announce_prefixes": [
        "annuncia",
        "annuncio",
        "announce",
        "comunica",
        "di a",
        "dillo a",
    ],
    "call_triggers": ["interfono", "chiama giu", "chiama piano di sotto", "campanello"],
}


class NormalizeTests(unittest.TestCase):
    def test_accenti_e_punteggiatura(self):
        self.assertEqual(normalize("Vieni GIÙ, subito!"), "vieni giu subito")
        self.assertEqual(normalize("  Città  "), "citta")
        self.assertEqual(normalize("è"), "e")

    def test_vuoto(self):
        self.assertEqual(normalize(""), "")
        self.assertEqual(normalize("   ..."), "")


class ClassifyTests(unittest.TestCase):
    def test_messaggio_annunciato(self):
        result = classify("annuncia vieni giù a cena", SETTINGS)
        self.assertIsNotNone(result)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "vieni giù a cena")

    def test_messaggio_con_prefisso_accentato(self):
        result = classify("annuncio: cena pronta!", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "cena pronta!")

    def test_prefisso_da_solo_non_e_messaggio(self):
        self.assertIsNone(classify("annuncia", SETTINGS))

    def test_di_a_destinatario_che(self):
        result = classify("di' a mattia che non capisco", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "non capisco")

    def test_di_a_destinatario_se(self):
        result = classify("di' a mattia se vuole venire a cena", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "se vuole venire a cena")

    def test_di_a_tutti(self):
        result = classify("di' a tutti che cena pronta", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "cena pronta")

    def test_annuncia_a_tutti(self):
        result = classify("annuncia a tutti che sono giu", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "sono giu")

    def test_dillo_a_tutti(self):
        result = classify("dillo a tutti che arrivo", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "arrivo")

    def test_fallback_risposta_annuncio(self):
        # Trascrizione ASR approssimativa ma Alexa conferma l'annuncio
        result = classify("te muribel", SETTINGS, response="annuncio in corso")
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "te muribel")

    def test_risposta_normale_non_e_annuncio(self):
        self.assertIsNone(
            classify("che tempo fa", SETTINGS, response="Purtroppo non so come aiutarti.")
        )
        # Una frase di chiamata resta una chiamata anche con risposta ambigua
        result = classify("interfono", SETTINGS, response="annuncio in corso")
        self.assertEqual(result.kind, "call")

    def test_messaggio_disabilitato(self):
        settings = dict(SETTINGS, detect_messages=False)
        self.assertIsNone(classify("annuncia ciao", settings))

    def test_chiamata(self):
        result = classify("interfono", SETTINGS)
        self.assertEqual(result.kind, "call")

    def test_chiamata_dentro_una_frase(self):
        result = classify("Alexa chiama giù per favore", SETTINGS)
        self.assertEqual(result.kind, "call")
        # "giu" senza accento e con parole intere
        result = classify("chiama giu", SETTINGS)
        self.assertEqual(result.kind, "call")
        # non deve scattare dentro un'altra parola
        self.assertIsNone(classify("chiama giulia", SETTINGS))

    def test_chiamata_disabilitata(self):
        settings = dict(SETTINGS, detect_calls=False)
        self.assertIsNone(classify("interfono", settings))

    def test_frase_ignota(self):
        self.assertIsNone(classify("che tempo fa", SETTINGS))

    def test_annuncio_ha_priorita_su_chiamata(self):
        result = classify("annuncia chiama giù", SETTINGS)
        self.assertEqual(result.kind, "message")
        self.assertEqual(result.text, "chiama giù")

    def test_to_dict(self):
        inc = Incoming(kind="call", text="", raw_summary="interfono", ts_ms=123, serial="S")
        self.assertEqual(
            inc.to_dict(),
            {"kind": "call", "text": "", "raw_summary": "interfono", "ts_ms": 123, "serial": "S"},
        )


class ConfigTests(unittest.TestCase):
    def test_roundtrip_e_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            self.assertEqual(cfg["url"], "amazon.it")
            self.assertTrue(cfg["detect_messages"])
            cfg.update(email="tizio@example.com", device_serial="ABC")
            cfg2 = Config(Path(tmp))
            self.assertEqual(cfg2["email"], "tizio@example.com")
            self.assertEqual(cfg2["device_serial"], "ABC")
            self.assertEqual(cfg2.get("sconosciuto", "x"), "x")

    def test_uuid_stabile(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            first = cfg.device_uuid()
            second = Config(Path(tmp)).device_uuid()
            self.assertEqual(first, second)
            self.assertEqual(len(first), 32)
            int(first, 16)  # esadecimale valido

    def test_uuid_con_trattini_migrato(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            cfg.update(
                uuid="65735571-c5a2-4e30-a1ef-b326e8c5667a",
                oauth={"authorization_code": "vecchio"},
                pending_cookies=[["a", "b"]],
            )
            uid = cfg.device_uuid()
            self.assertEqual(len(uid), 32)
            self.assertNotIn("-", uid)
            self.assertEqual(cfg["oauth"], {})  # sessione in attesa scartata
            self.assertEqual(cfg["pending_cookies"], [])
            self.assertEqual(Config(Path(tmp)).device_uuid(), uid)

    def test_migrazione_prefissi(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                '{"email": "a@b.it", "announce_prefixes": '
                '["annuncia", "annuncio", "announce", "comunica"]}',
                encoding="utf-8",
            )
            cfg = Config(Path(tmp))
            self.assertIn("di a", cfg["announce_prefixes"])
            self.assertIn("dillo a", cfg["announce_prefixes"])
            self.assertEqual(cfg["config_version"], 3)
            self.assertTrue(cfg["stay_in_background"])

    def test_migrazione_v3_riattiva_background(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                '{"email": "a@b.it", "stay_in_background": false, '
                '"announce_prefixes": ["avvisa"], "config_version": 2}',
                encoding="utf-8",
            )
            cfg = Config(Path(tmp))
            self.assertTrue(cfg["stay_in_background"])
            self.assertEqual(cfg["config_version"], 3)
            # Salvato su disco: un riavvio non rifà la migrazione
            self.assertEqual(json.loads(path.read_text())["config_version"], 3)

    def test_impostazione_background_rispettata_dopo_migrazione(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            cfg.update(stay_in_background=False)  # scelta esplicita dell'utente
            cfg2 = Config(Path(tmp))
            self.assertFalse(cfg2["stay_in_background"])

    def test_migrazione_prefissi_personalizzati(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                '{"email": "a@b.it", "announce_prefixes": ["avvisa"]}',
                encoding="utf-8",
            )
            cfg = Config(Path(tmp))
            self.assertEqual(cfg["announce_prefixes"][0], "avvisa")
            self.assertIn("di a", cfg["announce_prefixes"])

    def test_credenziali_e_clear_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            self.assertFalse(cfg.has_credentials())
            cfg.update(email="a@b.it", oauth={"refresh_token": "tok"})
            self.assertTrue(cfg.has_credentials())
            (cfg.cookie_dir() / "x.cookies").write_text("{}")
            cfg.clear_session()
            self.assertEqual(cfg["oauth"], {})
            self.assertEqual(cfg["pending_cookies"], [])
            self.assertFalse(cfg.has_credentials())  # cookie e token rimossi
            self.assertFalse(Config(Path(tmp)).has_credentials())

    def test_sessione_in_attesa(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            # Codice OAuth catturato dal browser ma non ancora verificato
            cfg.update(email="a@b.it", oauth={"authorization_code": "codice"})
            self.assertTrue(cfg.has_credentials())
            self.assertTrue(Config(Path(tmp)).has_credentials())
            cfg.clear_session()
            self.assertFalse(cfg.has_credentials())


class VoiceSearchTests(unittest.TestCase):
    def _touch(self, directory: Path, name: str) -> Path:
        path = directory / name
        path.write_bytes(b"x")
        return path

    def test_sceglie_la_qualita_migliore(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self._touch(d, "it_IT-riccardo-x_low.onnx")
            self._touch(d, "it_IT-paola-medium.onnx")
            self._touch(d, "it_IT-serena-high.onnx")
            self._touch(d, "en_US-lessac-medium.onnx")
            voice = audio.find_voice("it", None, [d])
            self.assertEqual(voice.name, "it_IT-serena-high.onnx")

    def test_preferisce_medium_a_x_low(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self._touch(d, "it_IT-riccardo-x_low.onnx")
            self._touch(d, "it_IT-paola-medium.onnx")
            voice = audio.find_voice("it", None, [d])
            self.assertEqual(voice.name, "it_IT-paola-medium.onnx")

    def test_modello_configurato_ha_priorita(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            chosen = self._touch(d, "mia-voce.onnx")
            self._touch(d, "it_IT-paola-medium.onnx")
            voice = audio.find_voice("it", str(chosen), [d])
            self.assertEqual(voice, chosen)

    def test_modello_configurato_inesistente_ricade_su_auto(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self._touch(d, "it_IT-paola-medium.onnx")
            voice = audio.find_voice("it", str(d / "manca.onnx"), [d])
            self.assertEqual(voice.name, "it_IT-paola-medium.onnx")

    def test_nessuna_voce(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(audio.find_voice("it", None, [Path(tmp)]))


class ConfigSecurityTests(unittest.TestCase):
    def test_permessi_cartelle_e_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "cfg"
            cfg = Config(base)
            self.assertEqual(stat.S_IMODE(base.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((base / "cookies").stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE((base / "cache").stat().st_mode), 0o700)
            cfg.update(email="a@b.it")
            self.assertEqual(stat.S_IMODE((base / "config.json").stat().st_mode), 0o600)

    def test_segreti_senza_portachiavi_restano_nel_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            with mock.patch(
                "alexa_interfono.config.secretstore.available", return_value=False
            ):
                in_keyring = cfg.save_secrets("a@b.it", "pw", "otp", True)
            self.assertFalse(in_keyring)
            self.assertEqual(cfg["password"], "pw")
            self.assertEqual(cfg["otp_secret"], "otp")
            self.assertFalse(cfg["secrets_in_keyring"])
            with mock.patch(
                "alexa_interfono.config.secretstore.available", return_value=False
            ):
                cfg.save_secrets("a@b.it", "pw", "otp", False)
            self.assertEqual(cfg["password"], "")
            self.assertEqual(cfg["otp_secret"], "")

    def test_segreti_nel_portachiavi_non_su_disco(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            cfg.update(email="a@b.it")
            stored = {}

            def fake_store(email, password=None, otp=None):
                stored.update(password=password, otp=otp)
                return True

            with (
                mock.patch(
                    "alexa_interfono.config.secretstore.available", return_value=True
                ),
                mock.patch(
                    "alexa_interfono.config.secretstore.store", side_effect=fake_store
                ),
            ):
                in_keyring = cfg.save_secrets("a@b.it", "pw", "otp", True)
            self.assertTrue(in_keyring)
            self.assertEqual(cfg["password"], "")
            self.assertEqual(cfg["otp_secret"], "")
            self.assertTrue(cfg["secrets_in_keyring"])
            self.assertEqual(stored, {"password": "pw", "otp": "otp"})
            with mock.patch(
                "alexa_interfono.config.secretstore.load", return_value=("pw", "otp")
            ):
                self.assertEqual(cfg.effective_secrets(), ("pw", "otp"))

    def test_migrazione_segreti_in_portachiavi(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(Path(tmp))
            cfg.update(email="a@b.it", password="pw", otp_secret="otp")
            with (
                mock.patch(
                    "alexa_interfono.config.secretstore.available", return_value=True
                ),
                mock.patch(
                    "alexa_interfono.config.secretstore.store", return_value=True
                ),
            ):
                self.assertTrue(cfg.migrate_secrets_to_keyring())
            self.assertEqual(cfg["password"], "")
            self.assertEqual(cfg["otp_secret"], "")
            self.assertTrue(cfg["secrets_in_keyring"])
            # Su disco non ci sono più segreti in chiaro
            raw = (Path(tmp) / "config.json").read_text()
            self.assertNotIn('"pw"', raw)
            self.assertNotIn('"otp"', raw)


class TrayMenuTests(unittest.TestCase):
    def test_voci_menu_e_stato(self):
        from alexa_interfono.tray import (
            ID_OPEN,
            ID_QUIT,
            ID_STATUS,
            TrayIcon,
        )

        tray = TrayIcon(lambda: None, lambda: None, lambda: None, lambda: None)
        tray.set_status("Echo Dot · Connesso")
        self.assertEqual(tray.displayed_text(), "Echo Dot · Connesso")
        self.assertEqual(tray._item_props(ID_OPEN)["label"].unpack(), "Apri Interfono")
        self.assertEqual(tray._item_props(ID_STATUS)["label"].unpack(), "Echo Dot · Connesso")
        self.assertTrue(tray._item_props(ID_OPEN)["enabled"].unpack())
        self.assertFalse(tray._item_props(ID_STATUS)["enabled"].unpack())
        tray.set_attention(True, "Chiamata dal piano di sopra")
        self.assertEqual(tray.displayed_text(), "Chiamata dal piano di sopra")
        self.assertEqual(tray._sni_prop("Status").unpack(), "NeedsAttention")
        tray.set_attention(False)
        self.assertEqual(tray._sni_prop("Status").unpack(), "Active")
        self.assertEqual(tray._sni_prop("Menu").unpack(), "/MenuBar")
        layout = tray._build_layout(0, -1)
        self.assertIsNotNone(layout)
        self.assertEqual(tray._item_props(ID_QUIT)["label"].unpack(), "Esci")


if __name__ == "__main__":
    unittest.main()
