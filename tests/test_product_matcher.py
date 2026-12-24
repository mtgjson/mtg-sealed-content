import unittest

from scripts.product_matcher import ProductMatcher, words


def matcher(**sets):
    return ProductMatcher((stem, {"products": {
        name: {"identifiers": identifiers} for name, identifiers in products.items()
    }}) for stem, products in sets.items())


class WordsTests(unittest.TestCase):
    def test_store_wording_reads_as_the_product_name(self):
        for listing, product in {
            # TCGplayer, Cardmarket
            "Modern Horizons 3 Collector Booster Display": "Modern Horizons 3 Collector Booster Box",
            "Magic 2015 M15 Booster Pack": "2015 Core Set Booster Pack",
            "Exodus Booster": "Exodus Booster Pack",
            "Secret Lair Drop Series: Corn Maze Superdrop: Secret Lair x KPop Demon Hunters: How It's Done":
                "Secret Lair Drop KPop Demon Hunters How It's Done",
            "Secret Lair Drop Series: Secret Scare Superdrop: Trick or Treat (Rainbow Foil)":
                "Secret Lair Drop Trick or Treat Foil",
            # ABU Games
            "Commander 2013 Deck #1 Eternal Bargain": "Commander 2013 Commander Deck Eternal Bargain",
            "9th Edition Theme Deck Box": "Ninth Edition Theme Deck Display",
            "Eventide Booster Pack (Loose)": "Eventide Booster Pack",
            "Return to Ravnica Event Deck Set of Two": "Return to Ravnica Event Decks Set of 2",
            # Miniature Market
            "MTG: Star Trek - Collector Booster Box (12)": "Star Trek Collector Booster Box",
            "MTG: Star Trek - Collector Commander Deck - We Are the Borg":
                "Star Trek Commander Deck We Are the Borg Collector's Edition",
            # Hareruya
            "Artist Series: Ian Miller Foil Edition [SLD]": "Secret Lair Drop Artist Series Ian Miller Foil",
        }.items():
            self.assertEqual(words(listing), words(product), listing)

    def test_different_products_stay_apart(self):
        for one, other in (
            ("Exodus Booster Pack", "Exodus Booster Box"),
            ("Exodus Booster Box", "Exodus Booster Box Case"),
            ("Star Trek Play Booster Pack", "Star Trek Collector Booster Pack"),
            ("Secret Lair Drop X", "Secret Lair Drop X Foil"),
            ("Secret Lair Drop X Foil", "Secret Lair Drop X Galaxy Foil"),
            ("Magic 2014 Booster Box", "Magic 2015 Booster Box"),
            ("Mirrodin Theme Decks Set of 4", "Mirrodin Theme Deck Display"),
            ("Secret Lair Spring Superdrop 2024 Bundle", "Secret Lair Bundle"),
        ):
            self.assertNotEqual(words(one), words(other), one)


class MatchTests(unittest.TestCase):
    def test_linked_id_settles_a_name_that_does_not_match(self):
        known = matcher(SLD={"Secret Lair Drop Special Guest Kelogsloops": {"mcmId": "5"}})
        found = known.match("Artist Series | Kelogsloops", links={"mcmId": "5"})
        self.assertEqual(found, ("Secret Lair Drop Special Guest Kelogsloops", "SLD", "linked id"))

    def test_linked_id_of_the_other_finish_is_refused(self):
        known = matcher(SLD={"Secret Lair Drop X Foil": {"tcgplayerProductId": "5"}})
        self.assertIsNone(known.match("Secret Lair Drop X", links={"tcgplayerProductId": "5"}))

    def test_links_to_two_products_settle_nothing(self):
        known = matcher(TST={"One": {"mcmId": "5"}, "Two": {"tcgplayerProductId": "6"}})
        self.assertIsNone(known.match("Three", links={"mcmId": "5", "tcgplayerProductId": "6"}))

    def test_linked_id_on_two_products_settles_nothing(self):
        known = matcher(TST={"One": {"mcmId": "5"}, "Two": {"mcmId": "5"}})
        self.assertIsNone(known.match("Three", links={"mcmId": "5"}))

    def test_linked_id_of_another_year_is_refused(self):
        known = matcher(MB1={"Mystery Booster Booster Pack (Convention Edition - 2019)": {"mcmId": "5"}})
        self.assertIsNone(known.match("Mystery Booster Convention Edition 2021", links={"mcmId": "5"}))
        self.assertIsNotNone(known.match("Mystery Booster Convention Edition", links={"mcmId": "5"}))

    def test_linked_id_and_name_of_two_products_settle_nothing(self):
        known = matcher(AFR={"2021 Arena Starter Kit": {}, "2021 Arena Starter Kit Amazon": {"mcmId": "5"}})
        self.assertIsNone(known.match("2021 Arena Starter Kit", links={"mcmId": "5"}))

    def test_store_set_must_agree(self):
        known = matcher(MOM={"March of the Machine Set Booster Pack": {}}, LTR={})
        name = "(1Pack) March of the Machine Set Booster Pack"
        self.assertIsNotNone(known.match(name, ["MOM"]))
        self.assertIsNone(known.match(name, ["LTR"]))

    def test_one_name_in_two_sets_needs_the_store_set(self):
        known = matcher(AAA={"Gift Box": {}}, BBB={"Gift Box": {}})
        self.assertIsNone(known.match("Gift Box"))
        self.assertEqual(known.match("Gift Box", ["BBB"]).stem, "BBB")

    def test_deck_set_without_a_count_finds_the_only_set(self):
        known = matcher(ECC={"Lorwyn Eclipsed Commander Decks Set of 2": {}})
        self.assertIsNotNone(known.match("Commander: Lorwyn Eclipsed: Deck Set"))

    def test_sibling_of_an_undefined_product_is_refused(self):
        for listing, sibling in (
            ("Duel Decks: Elspeth vs. Kiora: Kiora Deck", "Duel Decks Elspeth vs. Kiora Elspeth Deck"),
            ("Secret Lair Drop Dogs Are Better Than Cats", "Secret Lair Drop Cats Are Better Than Dogs"),
            ("Secret Lair x The Last of Us Part II", "Secret Lair Drop The Last of Us Part I"),
            ("Portal Three Kingdoms Wei Kingdom Deck", "Portal Three Kingdoms Wu Kingdom Deck"),
        ):
            self.assertIsNone(matcher(TST={sibling: {}}).match(listing), listing)
            self.assertIsNotNone(matcher(TST={sibling: {}, listing: {}}).match(listing), listing)

    def test_repeated_store_wording_is_not_another_product(self):
        known = matcher(TST={"Jace Commander Deck": {}})
        self.assertIsNotNone(known.match("Commander Deck: Jace Commander Deck"))

    def test_listing_that_says_both_pack_and_box_is_refused(self):
        known = matcher(MB2={"Mystery Booster 2 Booster Box": {}})
        self.assertIsNone(known.match("(1Pack) Mystery Booster 2 Booster BOX [MB2]"))

    def test_id_settled_in_this_run_is_linked(self):
        known = matcher(TST={"One": {}})
        found = known.match("Eins", links={"cardtraderId": "9"}, assigned={("cardtraderId", "9"): ("One", "TST")})
        self.assertEqual(found.name, "One")
