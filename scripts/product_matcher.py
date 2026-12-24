"""Decide which known product a store listing is, or that nothing settles it.

Used by check_product_fuzzy.py --auto. A wrong match puts one product's prices
on another, so every rule here refuses rather than guesses."""

from collections import Counter, defaultdict, namedtuple
import re
import unicodedata

from rapidfuzz import fuzz

Match = namedtuple("Match", "name stem reason")

ORDINALS = {
    "3rd": "third", "4th": "fourth", "5th": "fifth", "6th": "sixth", "7th": "seventh",
    "8th": "eighth", "9th": "ninth", "10th": "tenth",
}
NUMBER_WORDS = {
    "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "ten": "10",
}

# Applied in order to a lowercase name with no accents or apostrophes.
REWRITES = [(re.compile(pattern), replacement) for pattern, replacement in (
    # Hareruya's set code says a drop is one when its title does not
    (r"^(?!.*secret lair)(.*)\[sld\]", r"secret lair drop \1"),
    (r"\[[^\]]*\]", " "),
    # Pack counts, deck counts and "loose": the container is named beside them
    (r"\(\s*\d+\s*(packs?|decks|boxes)?\s*\)|\b\d+ boxes$|\(loose\)", " "),
    (r"^(mtg|magic: the gathering|magic the gathering)\b\s*[:|]?\s*", ""),
    (r"\bnon[ -]foil( edition| ver)?\b", " "),
    (r"\b(traditional |rainbow )?foil( edition| ver| version)?\b", " foil "),
    (r"\betched foil\b|\bfoil etched\b", " etched "),
    # Secret Lair: the superdrop, series and "Secret Lair x" say nothing of the drop
    (r"^secret lair drop series\s*[:|]", "secret lair drop "),
    (r"^(?!.*bundle)[^:]*(superdrop|doomsdrop)[^:]*:", "secret lair drop "),
    (r"^(?!.*bundle)secret lair drop ([a-z]+ )+superdrop( 20\d\d)?\b", "secret lair drop "),
    (r"^secret lair drop\s+secret lair x playstation:", "secret lair drop "),
    (r"\b(secret lair drop series|secret lair drop|secret lair|chaos vault)( x\b)?", " sld "),
    (r"\b(?:magic|core set|core) (20[12]\d)( core set| */ *m\d\d| m\d\d)?\b", r"\1 core set "),
    (r"\bmagic: the gathering\b", " "),
    (r"\bprerelease (guild )?(kit|pack)s?\b", "prerelease pack"),
    (r"\bbundle:? gift edition\b|\bholiday gift bundle\b", "gift bundle"),
    (r"\bfat pack bundle\b", "bundle"),
    (r"\bcollector commander deck\b(.*)", r"commander deck \1 collectors edition"),
    (r"\bset of ([a-z]+|\d+)\b", lambda m: f"setof{NUMBER_WORDS.get(m[1], m[1])}"),
    (r"\b(commander|planeswalker|intro|event|theme|brawl|challenger|championship) decks\b", r"\1 deck"),
    # The deck count is not stated, so any count of the same decks will do
    (r"\bdecks? set\b", "deck setofall"),
    (r"\bcountdown kit\b", "countdown"),
    (r"\bbox topper( booster| pack)*\b", "box topper pack"),
    (r"\b(booster|deck|pack) (display box|display|box)\b", r"\1 box"),
    (r"\bbooster(?! (pack|box|case|bundle|draft))\b(?=[^a-z]*$)", "booster pack"),
    (r"\bthemed? booster(?! (pack|box|case|set))\b", "theme booster pack"),
    (r"\bcommander (20\d\d)( commander)? deck\b|\bcommander (20\d\d)\b", lambda m: f"commander {m[1] or m[3]} commander deck"),
    # "Cats Are Better Than Dogs" is not "Dogs Are Better Than Cats"
    (r"\bthan (\w+)", r"than_\1"),
    # ABU numbers the decks of a set
    (r"#\d+\b", " "),
)]

# Words a name may repeat without meaning another product.
GENERIC = {"booster", "box", "bundle", "commander", "deck", "foil", "pack", "set", "sld"}
SAME = {**ORDINALS, "jp": "japanese", "en": "english"}
FILLER = {"the", "of", "a", "an", "and", "x", "mtg"}


def words(name):
    """The words of a product or listing name, spelled one way for all stores.
    A repeated word counts: a "Kiora vs. Elspeth" deck is told by the second one."""
    name = unicodedata.normalize("NFKC", re.sub(r"[®™©\u200b]", "", name)).replace("’", "'")
    name = "".join(c for c in unicodedata.normalize("NFD", name) if not unicodedata.combining(c))
    name = re.sub(r"['\"“”]", "", name.lower())
    name = re.sub(r"\s+", " ", name).strip()
    for pattern, replacement in REWRITES:
        name = re.sub(r"\s+", " ", pattern.sub(replacement, name)).strip()
    found = [SAME.get(word, word) for word in re.findall(r"\w+", name)]
    counts = Counter(word for word in found if word not in FILLER)
    repeated = {f"{word}*{n}" for word, n in counts.items() if n > 1 and word not in GENERIC}
    return frozenset(counts) | repeated


def years(tokens):
    return {token for token in tokens if re.fullmatch(r"(19|20)\d\d", token)}


class ProductMatcher:
    def __init__(self, sets):
        """sets yields (file stem, set data), as sealed_yaml.iter_sets does."""
        self.products, self.tokens, self.sorted_names = [], [], []
        self.by_tokens, self.by_id = defaultdict(list), defaultdict(list)
        for stem, data in sets:
            for name, product in data["products"].items():
                self.add_product(name, stem, product.get("identifiers") or {})

    def add_product(self, name, stem, identifiers):
        index = len(self.products)
        tokens = words(name)
        self.products.append((name, stem))
        self.tokens.append(tokens)
        self.sorted_names.append(" ".join(sorted(tokens)))
        self.by_tokens[tokens].append(index)
        if counted := {t for t in tokens if t.startswith("setof")}:
            self.by_tokens[tokens - counted | {"setofall"}].append(index)
        for key, value in identifiers.items():
            self.by_id[key, str(value)].append(index)

    def rank(self, name, stems=()):
        """Every (product name, stem), likeliest first, for a person to pick."""
        query = " ".join(sorted(words(name)))
        scores = [fuzz.ratio(query, sorted_name) + (10 if stem in stems else 0)
                  for sorted_name, (_, stem) in zip(self.sorted_names, self.products)]
        order = sorted(range(len(scores)), key=lambda index: -scores[index])
        return [self.products[index] for index in order]

    def match(self, name, stems=(), links=None, assigned=None):
        """The product a listing names, or None. stems are the sets the store
        files it under, links the ids it gives for the product elsewhere, and
        assigned the products of ids settled since loading, by (key, id)."""
        tokens = words(name)
        # Hareruya's "(1Pack) ... Booster BOX" contradicts itself
        if re.search(r"\(1 ?packs?\)", name, re.I) and "box" in tokens:
            return None
        linked = self._linked(tokens, links or {}, assigned or {})
        named = self._same_words(tokens, set(stems))
        if linked is None:
            return Match(*self.products[named], "same words") if named is not None else None
        # A link and a name that disagree settle nothing
        return Match(*self.products[linked], "linked id") if named in (None, linked) else None

    def _linked(self, tokens, links, assigned):
        linked = set()
        for key, value in links.items():
            linked.update(self.by_id.get((key, str(value)), ()))
            if (key, str(value)) in assigned:
                linked.add(self.products.index(assigned[key, str(value)]))
        if len(linked) != 1:
            return None
        index = linked.pop()
        finish = {"foil", "etched"}
        if tokens & finish != self.tokens[index] & finish:
            return None
        ours, theirs = years(tokens), years(self.tokens[index])
        if ours and theirs and not ours & theirs:
            return None
        return index

    def _same_words(self, tokens, stems):
        found = self.by_tokens.get(tokens, [])
        if stems and len(found) > 1:
            found = [i for i in found if self.products[i][1] in stems]
        if len(found) != 1 or (stems and self.products[found[0]][1] not in stems):
            return None
        return found[0]
