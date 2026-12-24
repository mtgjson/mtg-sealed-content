import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml
from scripts import load_new_products


class ReviewQueueTests(unittest.TestCase):
    def test_skipped_and_failed_queues_survive_successful_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            os.chdir(tmp)
            try:
                Path("data/products").mkdir(parents=True)
                Path("data/ignore.yaml").write_text("{}")
                old = {key: {"Pending": {"identifiers": {key: "123"}}}
                       for key in ("skipped", "failed", "active", "unregistered")}
                Path("data/review.yaml").write_text(yaml.safe_dump(old))
                def fail(_):
                    raise RuntimeError("offline")
                providers = {
                    "skipped": {"disabled": True, "identifier": "skipped"},
                    "failed": {"identifier": "failed", "load_func": fail},
                    "active": {"identifier": "active", "load_func": lambda _: [{"name": "New", "id": "456"}]},
                }
                with patch.object(load_new_products, "providers_dict", providers), contextlib.redirect_stdout(io.StringIO()):
                    load_new_products.main({})
                result = yaml.safe_load(Path("data/review.yaml").read_text())
                for key in ("skipped", "failed", "unregistered"):
                    self.assertEqual(result[key], old[key])
                self.assertEqual(set(result["active"]), {"New"})
                self.assertEqual(result["active"]["New"]["identifiers"], {"active": "456"})
            finally:
                os.chdir(previous)

    def test_queue_entries_carry_the_store_set_and_linked_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            previous = Path.cwd()
            os.chdir(tmp)
            try:
                Path("data/products").mkdir(parents=True)
                Path("data/ignore.yaml").write_text("{}")
                Path("data/products/AAA.yaml").write_text(yaml.safe_dump({"code": "aaa", "products": {
                    "Known": {"category": "DECK", "subtype": "DEFAULT",
                              "identifiers": {"mcmId": "1", "cardtraderId": "7"}},
                }}))
                providers = {
                    "cardMarket": {"identifier": "mcmId", "load_func": lambda _: [
                        {"name": "Known", "id": 1, "group": 50},
                        {"name": "New", "id": 2, "group": 50},
                        {"name": "Other", "id": 3, "group": 51},
                        {"name": "Twice", "id": 4, "group": 51}]},
                    "cardTrader": {"identifier": "cardtraderId", "load_func": lambda _: [
                        {"name": "Known", "id": 7, "group": 1, "links": {"mcmId": "3"}},
                        {"name": "Newer", "id": 8, "group": 1, "links": {"mcmId": "2"}},
                        {"name": "Copy", "id": 9, "group": 1, "links": {"mcmId": "4"}},
                        {"name": "Copy again", "id": 10, "group": 1, "links": {"mcmId": "4"}}]},
                }
                with patch.object(load_new_products, "providers_dict", providers), contextlib.redirect_stdout(io.StringIO()):
                    load_new_products.main({})
                result = yaml.safe_load(Path("data/review.yaml").read_text())
                self.assertEqual(result["cardMarket"]["New"]["sets"], ["AAA"])
                self.assertEqual(result["cardMarket"]["New"]["links"], {"cardtraderId": "8"})
                self.assertNotIn("sets", result["cardMarket"]["Other"])
                self.assertEqual(result["cardMarket"]["Other"]["links"], {"cardtraderId": "7"})
                self.assertEqual(result["cardTrader"]["Newer"]["links"], {"mcmId": "2"})
                # Two CardTrader listings naming one id settle nothing backwards
                self.assertNotIn("links", result["cardMarket"]["Twice"])
            finally:
                os.chdir(previous)


class StoreTitleTests(unittest.TestCase):
    def test_hareruya_title_in_latin_letters_beats_a_copied_english_one(self):
        self.assertEqual(load_new_products.hareruya_title({
            "product_name": "Secret Lair「Kamigawa Ink Foil Edition」 [SLD]",
            "product_name_en": "Secret Lair「Math Is For Blockers Foil Edition」 [SLD]",
        }), "Secret Lair「Kamigawa Ink Foil Edition」 [SLD]")
        self.assertEqual(load_new_products.hareruya_title({
            "product_name": "(36パック)《ストロングホールド ブースターBOX ●英語版》[STH]",
            "product_name_en": "(36Packs) 《Stronghold Booster BOX[ENG]》",
        }), "(36Packs) 《Stronghold Booster BOX[ENG]》")

    def test_hareruya_set_code_comes_from_the_japanese_title(self):
        self.assertEqual(load_new_products.hareruya_set_code("《エルドレインの王権》《●英語版》[ELD]"), "ELD")
        self.assertIsNone(load_new_products.hareruya_set_code("福袋"))

    def test_cardtrader_links_skip_a_choice_of_cardmarket_ids(self):
        self.assertEqual(load_new_products.cardtrader_links({"tcg_player_id": 5, "card_market_ids": [6]}),
                         {"tcgplayerProductId": "5", "mcmId": "6"})
        self.assertEqual(load_new_products.cardtrader_links({"tcg_player_id": None, "card_market_ids": [6, 7]}), {})
