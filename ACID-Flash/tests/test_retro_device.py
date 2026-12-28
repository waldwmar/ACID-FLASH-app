import gzip
import json
import tempfile
import unittest
from collections import deque
from pathlib import Path
from unittest import mock

from src.core import retro_device
from src.core.retro_device import (
    ATClient,
    ATError,
    detect_gammu,
    identify_tac,
    identify_usb,
    list_com_ports,
    mask_imei,
    parse_cbc,
    parse_cmgl,
    parse_cpbr,
    parse_creg,
    parse_csq,
    recommend,
    run_gammu,
)


class IdentifyUsbTests(unittest.TestCase):
    def test_known_brands(self):
        self.assertEqual(identify_usb(0x0421)["brand"], "Nokia")
        self.assertEqual(identify_usb("2e04")["brand"], "HMD")
        self.assertIn("Sony", identify_usb("0x0FCE")["brand"])
        self.assertEqual(identify_usb(0x04E8)["brand"], "Samsung")
        self.assertEqual(identify_usb(0x22B8)["brand"], "Motorola")
        self.assertEqual(identify_usb(0x1004)["brand"], "LG")
        self.assertEqual(identify_usb(0x1BBB)["brand"], "Alcatel / TCL")
        self.assertTrue(identify_usb(0x0421)["known"])
        self.assertFalse(identify_usb(0x0421)["is_cable"])

    def test_cable_chips_are_not_phones(self):
        for vid, brand in ((0x067B, "Prolific"), (0x0403, "FTDI")):
            info = identify_usb(vid, 0x2303)
            self.assertTrue(info["is_cable"])
            self.assertEqual(info["brand"], brand)
            self.assertIn("kabel", info["recommendation"])

    def test_known_service_modes(self):
        mtk = identify_usb(0x0E8D, 0x2000)
        self.assertIn("preloader", mtk["mode"])
        spreadtrum = identify_usb("1782", "4d00")
        self.assertIn("bootrom", spreadtrum["mode"])

    def test_unknown_and_invalid(self):
        unknown = identify_usb(0x1234, 0x5678)
        self.assertFalse(unknown["known"])
        self.assertEqual(unknown["vid"], "1234")
        self.assertFalse(identify_usb("nesmysl")["known"])
        self.assertFalse(identify_usb(None)["known"])

    def test_com_ports_never_crash(self):
        # pyserial may or may not be installed; either way a list comes back.
        self.assertIsInstance(list_com_ports(), list)


class ParserTests(unittest.TestCase):
    def test_battery_signal_network(self):
        self.assertEqual(parse_cbc("+CBC: 0,80\r\nOK"),
                         {"status": 0, "charging": False, "percent": 80})
        self.assertEqual(parse_cbc(["+CBC: 1,55,3950"])["voltage_mv"], 3950)
        signal = parse_csq("+CSQ: 20,0")
        self.assertEqual(signal["dbm"], -73)
        self.assertEqual(signal["quality"], "výborný")
        self.assertIsNone(parse_csq("+CSQ: 99,99")["dbm"])
        network = parse_creg('+CREG: 0,5,"00C3","1234"')
        self.assertTrue(network["registered"])
        self.assertTrue(network["roaming"])
        self.assertEqual(network["lac"], "00C3")
        self.assertEqual(parse_cbc("OK"), {})
        self.assertEqual(parse_csq("ERROR"), {})
        self.assertEqual(parse_creg(""), {})

    def test_contacts_and_sms(self):
        contacts = parse_cpbr(
            '+CPBR: 1,"+420777123456",145,"Mama"\r\n'
            '+CPBR: 2,"777000111",129,""\r\nOK')
        self.assertEqual(contacts[0]["name"], "Mama")
        self.assertEqual(contacts[0]["number"], "+420777123456")
        self.assertEqual(len(contacts), 2)
        messages = parse_cmgl(
            '+CMGL: 1,"REC READ","+420777123456",,"26/12/28,10:00:00+04"\r\n'
            "Ahoj,\r\ndruhy radek\r\n"
            '+CMGL: 2,"REC UNREAD","+420777000111",,"26/12/28,11:00:00+04"\r\n'
            "Druha SMS\r\nOK")
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[0]["text"], "Ahoj,\ndruhy radek")
        self.assertEqual(messages[1]["status"], "REC UNREAD")

    def test_mask_imei(self):
        self.assertEqual(mask_imei("356789012345678"), "35678901*****78")
        self.assertEqual(mask_imei("123"), "***")
        self.assertEqual(mask_imei(""), "")


class FakeTransport:
    """Scripted AT transport: replies queued per expected command prefix."""

    def __init__(self, script):
        self.script = dict(script)
        self.written = []
        self._pending = deque()

    def write(self, data: bytes) -> None:
        self.written.append(data)
        text = data.decode("utf-8", errors="replace")
        if "\x1a" in text:  # SMS body terminator
            self._pending.extend(self.script.get("<SMS_BODY>", []))
            return
        command = text.strip()
        for prefix, reply in self.script.items():
            if command.startswith(prefix):
                self._pending.extend(reply)
                return
        self._pending.extend([command, "ERROR"])

    def readline(self) -> bytes:
        if not self._pending:
            return b""
        return (self._pending.popleft() + "\r\n").encode("utf-8")


def _client(script):
    transport = FakeTransport(script)
    return ATClient(transport), transport


class ATClientTests(unittest.TestCase):
    def test_identify_masks_imei(self):
        client, _ = _client({
            "ATI": ["Nokia 6230i", "OK"],
            "AT+CGMI": ["Nokia", "OK"],
            "AT+CGMM": ["6230i", "OK"],
            "AT+CGMR": ["V 03.88", "OK"],
            "AT+CGSN": ["356789012345678", "OK"],
        })
        info = client.identify()
        self.assertEqual(info["manufacturer"], "Nokia")
        self.assertEqual(info["model"], "6230i")
        self.assertEqual(info["revision"], "V 03.88")
        self.assertEqual(info["imei_masked"], "35678901*****78")
        self.assertNotIn("356789012345678", json.dumps(info))

    def test_battery_signal_network(self):
        client, _ = _client({
            "AT+CBC": ["+CBC: 1,80", "OK"],
            "AT+CSQ": ["+CSQ: 15,0", "OK"],
            "AT+CREG?": ["+CREG: 0,1", "OK"],
        })
        battery = client.battery()
        self.assertEqual(battery["percent"], 80)
        self.assertTrue(battery["charging"])
        self.assertEqual(client.signal()["rssi"], 15)
        self.assertTrue(client.network()["registered"])

    def test_contacts_read_and_add(self):
        client, transport = _client({
            "AT+CPBR": ['+CPBR: 1,"+420777123456",145,"Mama"', "OK"],
            "AT+CPBW": ["OK"],
        })
        self.assertEqual(client.contacts()[0]["name"], "Mama")
        self.assertTrue(client.add_contact("+420777123456", "Mama"))
        self.assertIn(b'AT+CPBW=,"+420777123456",145,"Mama"',
                      transport.written[-1])
        with self.assertRaises(ValueError):
            client.add_contact("abc; rm -rf", "X")

    def test_sms_list_and_send(self):
        client, transport = _client({
            "AT+CMGF=1": ["OK"],
            "AT+CMGL": ['+CMGL: 1,"REC READ","+420777123456",,'
                        '"26/12/28,10:00:00+04"', "Ahoj", "OK"],
            "AT+CMGS": [">"],
            "<SMS_BODY>": ["+CMGS: 42", "OK"],
        })
        messages = client.sms_list()
        self.assertEqual(messages[0]["text"], "Ahoj")
        result = client.send_sms("+420777123456", "Test zprava")
        self.assertEqual(result, {"reference": 42})
        self.assertTrue(transport.written[-1].endswith(b"\x1a"))

    def test_error_raises(self):
        client, _ = _client({})
        with self.assertRaises(ATError):
            client.battery()
        self.assertFalse(client.ping())


class RecommendAndTacTests(unittest.TestCase):
    def test_recommendations(self):
        nokia = recommend("Series 40")
        self.assertIn("Phoenix", nokia["tool"])
        self.assertIn("Kabel:", nokia["text"])
        self.assertIn("MAIN", " ".join(recommend("SEMC DB2010")["notes"]))
        self.assertIn("preloader",
                      " ".join(recommend("MediaTek MTK")["notes"]))
        generic = recommend("neznama platforma")
        self.assertTrue(generic["cable"])
        self.assertTrue(recommend("")["text"])

    def test_identify_tac_synthetic(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = {"brands": ["Nokia"], "models": ["6230i"],
                       "tac": {"35678901": [0, 0]}}
            with gzip.open(Path(tmp) / "tac.json.gz", "wt",
                           encoding="utf-8") as stream:
                json.dump(payload, stream)
            found = identify_tac("356789012345678", data_dir=tmp)
            self.assertEqual(found, {"tac": "35678901", "brand": "Nokia",
                                     "model": "6230i"})
            self.assertIsNone(identify_tac("111111111111111", data_dir=tmp))
            self.assertIsNone(identify_tac("123", data_dir=tmp))

    def test_identify_tac_bundled(self):
        # Bundled tac.json.gz via device_database: result is None or a
        # {tac, brand, model} dict; the full IMEI never comes back.
        result = identify_tac("356789012345678")
        if result is not None:
            self.assertEqual(result["tac"], "35678901")
            self.assertIn("brand", result)
            self.assertNotIn("356789012345678", json.dumps(result))
        self.assertIsNone(identify_tac("123"))


class GammuTests(unittest.TestCase):
    def test_detect_and_run(self):
        with mock.patch.object(retro_device.shutil, "which",
                               return_value=None):
            self.assertIsNone(detect_gammu())
            with self.assertRaises(FileNotFoundError):
                run_gammu(["--identify"])
        with mock.patch.object(retro_device.shutil, "which",
                               return_value="/usr/bin/gammu"), \
                mock.patch.object(retro_device.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="ok",
                                         stderr="")
            result = run_gammu(["--identify"])
            self.assertEqual(result["returncode"], 0)
            self.assertEqual(run.call_args[0][0],
                             ["/usr/bin/gammu", "--identify"])


if __name__ == "__main__":
    unittest.main()
