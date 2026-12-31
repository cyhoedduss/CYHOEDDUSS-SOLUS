import unittest

from solus.chat import intents


class IntentTest(unittest.TestCase):
    def test_commands(self):
        cases = {
            "catat beli beras": "/catat beli beras",
            "Tolong buatkan catatan: bayar listrik besok": "/catat bayar listrik besok",
            "lihat catatan besok": "/catatan besok",
            "catatan hari ini?": "/catatan hari ini",
            "selesaikan catatan 2": "/selesai 2",
            "ingat bahwa saya tinggal di Medan": "/ingat saya tinggal di Medan",
        }
        for text, want in cases.items():
            self.assertEqual(intents.to_command(text), want, text)

    def test_not_commands(self):
        for text in ("kamu ingat tidak namaku?", "catatan sejarah Indonesia itu apa?",
                     "hapus catatan beras", "bagaimana cara mencatat yang baik?"):
            self.assertIsNone(intents.to_command(text), text)

    def test_web(self):
        for text in ("cuaca hari ini", "bagaimana cuaca besok di Medan?", "besok hujan tidak?",
                     "berita terbaru tentang AI", "info teknologi terbaru", "update AI hari ini",
                     "cari di internet harga emas", "/cari harga emas"):
            self.assertIsNotNone(intents.web_intent(text), text)

    def test_not_web(self):
        for text in ("apa itu cuaca?", "apa kabar hari ini?", "aku kehujanan hari ini",
                     "cara membuat berita yang baik", "cuaca buruk membuatku sedih"):
            self.assertIsNone(intents.web_intent(text), text)

    def test_place(self):
        self.assertEqual(intents.place_from_memories([{"content": "saya tinggal di Medan."}]), "Medan")

    def test_quick_tool(self):
        self.assertEqual(intents.quick_tool("jam berapa sekarang?"), "time")
        self.assertEqual(intents.quick_tool("Tanggal berapa hari ini?"), "time")
        self.assertEqual(intents.quick_tool("cek baterai"), "device")
        self.assertEqual(intents.quick_tool("cek batrai"), "device")
        self.assertEqual(intents.quick_tool("status perangkat"), "device")
        self.assertEqual(intents.quick_tool("daftar file di storage"), "files")
        self.assertIsNone(intents.quick_tool("cara cek baterai yang awet"))
        self.assertIsNone(intents.quick_tool("jam berapa biasanya toko buka di Jakarta?"))

    def test_detect_tool_groups_and_scoping(self):
        from solus.tools.registry import select_tools_for_message
        tools_notes, grp_notes = select_tools_for_message("lihat catatan besok")
        self.assertEqual(grp_notes, {"notes"})
        self.assertIn("get_current_time", [t.__name__ for t in tools_notes])
        self.assertNotIn("web_search", [t.__name__ for t in tools_notes])
        _, grp_multi = select_tools_for_message("cari harga emas lalu simpan ke file emas.md")
        self.assertTrue({"web", "files"}.issubset(grp_multi))
        tools_all, grp_all = select_tools_for_message("halo apa kabar")
        self.assertEqual(grp_all, {"notes", "files", "web", "memory", "device"})
        self.assertGreaterEqual(len(tools_all), 4)


if __name__ == "__main__":
    unittest.main()
