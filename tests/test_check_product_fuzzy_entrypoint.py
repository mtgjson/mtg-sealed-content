import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class FuzzyEntrypointTests(unittest.TestCase):
    def run_python(self, arguments, directory):
        return subprocess.run(
            [sys.executable, *arguments], cwd=directory,
            env={**os.environ, 'PYTHONPATH': str(ROOT)},
            text=True, capture_output=True, timeout=20,
        )


    def test_imports_do_not_fetch_read_data_or_prompt(self):
        code = '''
import argparse
import importlib
import requests
import yaml
from thefuzz import fuzz
from unittest.mock import patch
from pathlib import Path
with patch('requests.sessions.Session.request', side_effect=AssertionError('network')), \\
     patch('builtins.open', side_effect=AssertionError('file access')), \\
     patch.object(Path, 'open', side_effect=AssertionError('path access')), \\
     patch.object(Path, 'glob', side_effect=AssertionError('directory scan')), \\
     patch('builtins.input', side_effect=AssertionError('prompt')), \\
     patch.object(argparse.ArgumentParser, 'parse_args', side_effect=AssertionError('CLI parsing')):
    for name in ('check_product_fuzzy',):
        module = importlib.import_module('scripts.' + name)
        assert callable(module.main)
'''
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_python(['-c', code], directory)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, '')


    def test_fuzzy_cli_still_applies_match(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / 'data/products').mkdir(parents=True)
            name = 'Example Set Collector Booster Box'
            path = base / 'data/products/TST.yaml'
            path.write_text(yaml.safe_dump({'code': 'tst', 'products': {
                name: {'category': 'BOOSTER_BOX', 'subtype': 'COLLECTOR', 'identifiers': {}},
            }}))
            review = base / 'data/review.yaml'
            review.write_text(yaml.safe_dump({'vendor': {name: {'identifiers': {'vendorId': '123'}}}}))
            result = self.run_python([str(ROOT / 'scripts/check_product_fuzzy.py'), '--auto'], directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(yaml.safe_load(path.read_text())['products'][name]['identifiers'], {'vendorId': '123'})
            self.assertEqual(yaml.safe_load(review.read_text()), {'vendor': {}})



    def run_auto(self, products, queue, *flags):
        """Returns the products' identifiers and what is left of the queue."""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / 'data/products').mkdir(parents=True)
            path = base / 'data/products/TST.yaml'
            path.write_text(yaml.safe_dump({'code': 'tst', 'products': {
                name: {'category': 'BOX_SET', 'subtype': 'SECRET_LAIR', 'identifiers': identifiers}
                for name, identifiers in products.items()
            }}))
            review = base / 'data/review.yaml'
            review.write_text(yaml.safe_dump(queue))
            result = self.run_python([str(ROOT / 'scripts/check_product_fuzzy.py'), '--auto', *flags], directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.output = result.stdout
            known = yaml.safe_load(path.read_text())['products']
            return ({name: product['identifiers'] for name, product in known.items()},
                    yaml.safe_load(review.read_text()))

    def test_auto_leaves_two_listings_of_one_name(self):
        queue = {'vendor': {'Drop A': {'identifiers': {'vendorId': '1'}},
                            'Drop A 1': {'identifiers': {'vendorId': '2'}}}}
        products = {'Drop A': {}, 'Drop B': {}}
        self.assertEqual(self.run_auto(products, queue), (products, queue))

    def test_auto_leaves_two_listings_claiming_one_product(self):
        queue = {'vendor': {'Drop A Booster Box': {'identifiers': {'vendorId': '1'}},
                            'Drop A Booster Display': {'identifiers': {'vendorId': '2'}}}}
        products = {'Drop A Booster Box': {}}
        self.assertEqual(self.run_auto(products, queue), (products, queue))

    def test_auto_never_replaces_an_id(self):
        queue = {'vendor': {'Drop A': {'identifiers': {'vendorId': '2'}}}}
        products = {'Drop A': {'vendorId': '1'}}
        self.assertEqual(self.run_auto(products, queue), (products, queue))

    def test_auto_match_settles_the_listing_linked_to_it(self):
        queue = {'cardMarket': {'Anderer Name': {'identifiers': {'mcmId': '1'}, 'links': {'cardtraderId': '2'}}},
                 'cardTrader': {'Drop A': {'identifiers': {'cardtraderId': '2'}}}}
        known, left = self.run_auto({'Drop A': {}}, queue)
        self.assertEqual(known, {'Drop A': {'cardtraderId': '2', 'mcmId': '1'}})
        self.assertEqual(left, {'cardMarket': {}, 'cardTrader': {}})

    def test_auto_leaves_a_claim_that_only_a_new_id_reveals(self):
        # The second Cardmarket listing names the product through the CardTrader id
        queue = {'cardMarket': {'Drop A': {'identifiers': {'mcmId': '1'}},
                                'Anderer Name': {'identifiers': {'mcmId': '2'}, 'links': {'cardtraderId': '3'}}},
                 'cardTrader': {'Drop A': {'identifiers': {'cardtraderId': '3'}}}}
        known, left = self.run_auto({'Drop A': {}}, queue)
        self.assertEqual(known, {'Drop A': {'cardtraderId': '3'}})
        self.assertEqual(left, {'cardMarket': queue['cardMarket'], 'cardTrader': {}})

    def test_dry_run_prints_the_same_matches_and_writes_nothing(self):
        products = {'Drop A': {}, 'Drop B': {'mcmId': '9'}}
        queue = {'cardMarket': {'Anderer Name': {'identifiers': {'mcmId': '1'}, 'links': {'cardtraderId': '2'}},
                                'Drop B': {'identifiers': {'mcmId': '8'}}},
                 'cardTrader': {'Drop A': {'identifiers': {'cardtraderId': '2'}}}}
        self.assertEqual(self.run_auto(products, queue, '--dry-run'), (products, queue))
        dry = self.output.replace(' (dry run, nothing written)', '')
        self.run_auto(products, queue)
        self.assertEqual(dry, self.output.replace('matched [', '['))
        self.assertIn('2 matched, 1 conflicts, 1 left', dry)

    def test_auto_reads_an_entry_with_empty_sets_and_links(self):
        queue = {'vendor': {'Drop A': {'identifiers': {'vendorId': '1'}, 'sets': None, 'links': None}}}
        self.assertEqual(self.run_auto({'Drop A': {}}, queue), ({'Drop A': {'vendorId': '1'}}, {'vendor': {}}))

    def test_auto_keeps_a_foil_id_off_its_undefined_sibling(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / 'data/products').mkdir(parents=True)
            name = 'Secret Lair Drop The Unfathomable Crushing Brutality of Basic Lands'
            path = base / 'data/products/TST.yaml'
            path.write_text(yaml.safe_dump({'code': 'tst', 'products': {
                name: {'category': 'BOX_SET', 'subtype': 'SECRET_LAIR', 'identifiers': {}},
            }}))
            review = base / 'data/review.yaml'
            queue = {'vendor': {f'{name} Foil': {'identifiers': {'vendorId': '123'}}}}
            review.write_text(yaml.safe_dump(queue))
            result = self.run_python(
                [str(ROOT / 'scripts/check_product_fuzzy.py'), '--auto'], directory)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(yaml.safe_load(path.read_text())['products'][name]['identifiers'], {})
            self.assertEqual(yaml.safe_load(review.read_text()), queue)
