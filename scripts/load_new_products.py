if __package__:
    from .atomic_write import atomic_write
    from . import sealed_yaml
else:
    from atomic_write import atomic_write
    import sealed_yaml

import json
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import requests
import yaml

from bs4 import BeautifulSoup
from urllib.parse import urlparse


DEFAULT_TCGAPI_VERSION = "v1.39.0"


def get_cardKingdom():
    sealed_url = "https://api.cardkingdom.com/api/sealed_pricelist"
    r = requests.get(sealed_url, timeout=(10, 60))
    r.raise_for_status()
    ck_data = json.loads(r.content)
    output_data = ck_data['data']
    output_data = [x for x in output_data if "Pure Bulk:" not in x['name']]
    # CK tags its foreign-language products "(Non-English JAPANESE)".
    output_data = [x for x in output_data if not re.search(r"\(Non[- ]English\b", x['name'])]
    for product in output_data:
        product['name'] = normalize_cardkingdom_name(product['name'])
        product['group'] = product.get('edition')
    return output_data


def normalize_cardkingdom_name(name):
    """Rewrite a Card Kingdom sealed title into the naming used in
    data/products, so it matches (or creates) the right product as is:
    "Secret Lair Drop - Secret Lair x The Hobbit: Smaug's Spoils - Non-Foil"
    becomes "Secret Lair Drop The Hobbit Smaug's Spoils"."""
    # Chaos Vault is CK's shelf for Secret Lair drops; a few titles also lack
    # the "Drop" or put a colon after it.
    name = re.sub(r"^(Chaos Vault|Secret Lair Drop:?)\s+-?\s*|^(?=Secret Lair x )", "Secret Lair Drop - ", name)
    name = name.replace("Secret Lair Drop - Secret Lair x ", "Secret Lair Drop - ")
    name = re.sub(r"^Universes Beyond: ", "", name)
    # The finish suffix: non-foil is the unmarked product, foils keep their kind.
    name = re.sub(r" - (Non-Foil|Regular)$", "", name)
    name = re.sub(r" - Foil Etched$", " Etched", name)
    name = re.sub(r" - Complete Set \(Factory Sealed\)$", " MTGO Redemption", name)
    name = re.sub(r" - Complete FOIL Set \(Factory Sealed\)$", " MTGO Redemption Foil", name)
    # Punctuation Secret Lair names leave out ("Vol.2" keeps a space); other
    # products start with their set's name, punctuation included.
    if name.startswith("Secret Lair Drop"):
        name = re.sub(r"\.(?=\d)", " ", name)
        name = re.sub(r"[.:|]", "", name)
        name = re.sub(r"(?<=\w)-(?=\w)", " ", name)
    name = name.replace("’", "'")
    name = name.replace(" - ", " ")
    return re.sub(r"\s+", " ", name).strip()


def normalize_tcgplayer_name(name):
    """Rewrite a TCGplayer Secret Lair title into the naming used in
    data/products, so it matches (or creates) the right product as is:
    "Secret Lair Drop Secret Lair x Marvel Zombies Traditional Foil Edition"
    becomes "Secret Lair Drop Marvel Zombies Foil"."""
    if "Secret Lair" not in name:
        return name
    name = re.sub(r"^(Secret Lair Drop )?Secret Lair x ", "Secret Lair Drop ", name)
    # The finish suffix: non-foil is the unmarked product, foils keep their kind.
    name = re.sub(r" Non Foil( Edition)?$", "", name)
    name = re.sub(r" Traditional Foil( Edition| Version)?$", " Foil", name)
    name = re.sub(r" Foil Etched Edition$", " Etched", name)
    return re.sub(r" Foil Edition$", " Foil", name)


def tcgdownload(url, params, api_version, auth_code):
    header = {
        "Authorization": f"Bearer {auth_code}"
    }  # Need to figure out the correct headers for TCG API
    # Need to figure out the correct version for TCG API
    r = requests.get(
        url.replace("[API_VERSION]", api_version), params=params,
        headers=header, timeout=(10, 60),
    )
    # A group holding none of the requested product types answers 404.
    if r.status_code == 404 and b"No products were found" in r.content:
        return b""
    r.raise_for_status()
    # print(r.ok)
    return r.content


def get_tcgplayer(api_version, auth_code):
    # get set ids
    magic_set_ids = []
    api_offset = 0
    product_types = [
        "Booster Box",
        "Booster Pack",
        "Sealed Products",
        "Intro Pack",
        "Fat Pack",
        "Box Sets",
        "Precon/Event Decks",
        "Magic Deck Pack",
        "Magic Booster Box Case",
        "All 5 Intro Packs",
        "Intro Pack Display",
        "3x Magic Booster Packs",
        "Booster Battle Pack",
    ]

    skip_tags = [
        "Omega Pack",
        "Omega Box",
        "Omega Booster",
        "Omega Collector",
        "Sleeved",
    ]

    sld_skip_tags = [
        "Bundle",
    ]

    while True:
        api_response = tcgdownload(
            "https://api.tcgplayer.com/[API_VERSION]/catalog/categories/1/groups",
            {"offset": str(api_offset), "limit": 100},
            api_version,
            auth_code,
        )

        if not api_response:
            # No more entries
            break

        response = json.loads(api_response)
        if not response["results"]:
            # No more entries
            break

        for magic_set in response["results"]:
            magic_set_ids.append((magic_set["groupId"], magic_set["name"]))

        api_offset += len(response["results"])

        if len(response["results"]) < 100:
            break

    print(f"Loaded {len(magic_set_ids)} sets")

    sealed_data = []
    for group_id in magic_set_ids:
        api_offset = 0
        print(group_id)
        while True:
            api_response = tcgdownload(
                "https://api.tcgplayer.com/[API_VERSION]/catalog/products",
                {
                    "offset": str(api_offset),
                    "limit": 100,
                    "categoryId": 1,
                    "groupId": str(group_id[0]),
                    "getExtendedFields": True,
                    "productTypes": ",".join(product_types),
                },
                api_version,
                auth_code,
            )

            if not api_response:
                # No more entries
                break

            try:
                response = json.loads(api_response)
            except json.decoder.JSONDecodeError:
                print(f"Unable to decode TCGPlayer API Response {api_response}")
                break

            if not response["results"]:
                print(f"Issue with Sealed Product for Group ID: {group_id}: {response}")
                break

            for product in response["results"]:
                product_name = product["cleanName"]
                if any(tag.lower() in product_name.lower() for tag in skip_tags):
                    continue

                if "secret lair" in group_id[1].lower() or "secret lair" in product_name.lower():
                    if any(tag.lower() in product_name.lower() for tag in sld_skip_tags):
                        continue

                cleaned_data = [
                    {
                        "name": normalize_tcgplayer_name(product_name),
                        "id": product["productId"],
                        "group": group_id[0],
                        "releaseDate": product["presaleInfo"].get("releasedOn"),
                    }
                ]
                sealed_data.extend(cleaned_data)

            api_offset += len(response["results"])

            # If we got fewer results than requested, no more data is needed
            if len(response["results"]) < 100:
                print(f"Found {api_offset} products")
                break
    return sealed_data


def get_tcg_auth_code(secret):
    if not secret:
        return DEFAULT_TCGAPI_VERSION, ""
    tcg_post = requests.post(
        "https://api.tcgplayer.com/token",
        data={
            "grant_type": "client_credentials",
            "client_id": secret.get("client_id"),
            "client_secret": secret.get("client_secret"),
        },
        timeout=60,
    )
    if not tcg_post.ok:
        print(f"Unable to contact TCGPlayer. Reason: {tcg_post.reason}")
        return DEFAULT_TCGAPI_VERSION, ""
    request_as_json = json.loads(tcg_post.text)

    api_version = secret.get("api_version", DEFAULT_TCGAPI_VERSION)

    return api_version, str(request_as_json.get("access_token", ""))


def get_cardmarket():
    product_list_url = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_nonsingles_1.json"
    r = requests.get(product_list_url, timeout=(10, 60))
    r.raise_for_status()
    mkm_data = json.loads(r.content)
    product_list = mkm_data["products"]

    category_types = [
        "Magic Booster",
        "Magic Display",
        "Magic Intropack",
        "Magic Fatpack",
        "Magic Theme Deck Display",
        "Magic TournamentPack",
        "Magic Starter Deck",
        "MtG Set"
    ]

    # "MtG Set" contains a mix of sealed product and bundles of cards
    # This list filters the bundles of cards away from all sets
    skip_tags = [
        "(Sleeve)",
        "(Sleeves)",
        "Accessories set",
        "Art Cards Set",
        "Art Series Set",
        "Attraction Set",
        "Borderless Planeswalkers Set",
        "Common Set",
        "Contraption Set",
        "Creature Forge",
        "CustomSet",
        "Dual Lands Set",
        "Empty",
        "Extended-Art Frames set",
        "Fetchland Set",
        "GnD Cards",
        "Land Set",
        "LocalProAlters Tokens",
        "Masterpiece Set",
        "Mythic Set",
        "Omega Booster",
        "Omega Box",
        "Oversized",
        "P9 Set",
        "Phenomena Set",
        "Plane Set",
        "Planechase Set",
        "Planes Set",
        "Prerelease Promo",
        "Rare Set",
        "Relic Tokens",
        "SAWATARIX",
        "Scene Set",
        "Scheme Set",
        "Showcase Frame set",
        "Special set",
        "Sticker Set",
        "Summary Set",
        "Time Shifted Set",
        "Timeshifted Set",
        "Token Set", # we can't use "Token" because it is a common word
        "Tokens Set",
        "Tokens for MTG",
        "Uncommon Set",
    ]

    # "MtG Set" has a suffix "Full Set" that implies "bundles of cards"
    # except for these two series where it implies "sealed" instead
    full_set_ok = [
        "Signature Spellbook",
        "From the Vault",
        "Duel Deck"
    ]

    sealed_data = []

    # idProduct,Name,"Category ID","Category","Expansion ID","Metacard ID","Date Added"
    for product in product_list:
        if product["categoryName"] not in category_types:
            continue

        product_name = product["name"]
        if any(tag.lower() in product_name.lower() for tag in skip_tags):
            continue
        if "Full Set" in product_name and not any(tag in product_name for tag in full_set_ok):
            continue
        if "Secret Lair" in product_name and " Set" in product_name:
            continue
        if "Secret Lair" in product_name and " Booster" in product_name:
            continue

        sealed_data.extend([
            {
                "name": product_name,
                "id": product["idProduct"],
                "group": product.get("idExpansion"),
                "releaseDate": product["dateAdded"],
            }
        ])

    print(f"Parsed {len(sealed_data)} products")

    return sealed_data


def ctdownload(url, params, token):
    header = {
        "Authorization": f"Bearer {token}"
    }
    r = requests.get(url, params=params, headers=header, timeout=(10, 60))
    r.raise_for_status()
    return r.content


def cardtrader_links(blueprint):
    """The ids CardTrader gives for the same product at other stores. Several
    Cardmarket ids on one blueprint name no single product, so none is kept."""
    links = {}
    if blueprint.get("tcg_player_id"):
        links["tcgplayerProductId"] = str(blueprint["tcg_player_id"])
    cardmarket_ids = blueprint.get("card_market_ids") or []
    if len(cardmarket_ids) == 1:
        links["mcmId"] = str(cardmarket_ids[0])
    return links


def load_cardtrader(secret):
    token = secret.get("ct_token")

    allExpansions = json.loads(ctdownload("https://api.cardtrader.com/api/v2/expansions", None, token))

    # game_id = 1 -> mtg
    mtgExpansions = [x for x in allExpansions if x["game_id"] == 1]

    # all the categories containing sealed product
    category_types = [4,5,7,10,13,17,23,24]

    skip_tags = [
        "Basic Land Pack",
        "Relic Tokens",
        "Creature Forge",
        "Omega Pack",
        "Omega Box",
        "Sleeved",
    ]

    sld_skip_tags = [
        "Booster",
        "Set",
        "Serialized",
    ]

    sealed_data = []

    for exp in mtgExpansions:
        print(f"({exp['id']}, '{exp['name']}')")

        blueprints = json.loads(ctdownload("https://api.cardtrader.com/api/v2/blueprints/export", {"expansion_id": exp["id"]}, token))

        count = 0
        for blueprint in blueprints:
            if not isinstance(blueprint, dict):
                print(f"Product {blueprint} incorrectly formatted")
                continue
            if blueprint["game_id"] != 1:
                continue
            if blueprint["category_id"] not in category_types:
                continue
            
            if blueprint.get("version", ""):
                product_name = blueprint["name"]+" "+blueprint["version"]
            else:
                product_name = blueprint["name"]

            if any(tag.lower() in product_name.lower() for tag in skip_tags):
                continue

            if "Secret Lair" in product_name:
                if any(tag.lower() in product_name.lower() for tag in sld_skip_tags):
                    continue

            count += 1
            sealed_data.extend([
                {
                    "name": product_name,
                    "id": blueprint["id"],
                    "group": exp["id"],
                    "links": cardtrader_links(blueprint),
                }
            ])

        print(f"Found {count} products")

    return sealed_data


def load_cardkingdom(secret):
    return get_cardKingdom()


def preload_tcgplayer(secret):
    api_version, tcg_auth_code = get_tcg_auth_code(secret)
    secret["api_version"] = api_version
    secret["tcg_auth_code"] = tcg_auth_code


def load_tcgplayer(secret):
    api_version = secret.get("api_version")
    tcg_auth_code = secret.get("tcg_auth_code")
    return get_tcgplayer(api_version, tcg_auth_code)


def load_cardmarket(secret):
    return get_cardmarket()


def load_miniaturemarket(secret):
    skip_tags = [
        "100+",
        "Alcove Edge",
        "Alcove Edge",
        "Arkhive",
        "Counter",
        "Life Pad",
        "Playmat",
        "Pocket",
        "Sleeve",
        "Soft Crate",
        "Tray",
        "Xenoskin",
        "Omega Box",
        "In-Store Event",
    ]

    sealed_data = []

    page = 0
    while True:
        page += 1
        link = "https://www.miniaturemarket.com/widgets/cms/navigation/be53d253d6bc3258a8160556dda3e9b2?no-aggregations=1&order=name-asc&p=" + str(page)
        print(f"Parsing page {page}")

        header = {
            "User-Agent": "curl/8.6",
        }
        r = requests.get(link, headers=header, timeout=(10, 60))
        r.raise_for_status()
        soup = BeautifulSoup(r.content, 'html.parser')

        for div in soup.find_all('div', attrs={"class": "card-body"}):
            try:
                title = div.find('input', attrs={"name": "product-name"}).get("value")
                mmId = div.find('input', attrs={"name": "product-id"}).get("value")
            except Exception:
                continue

            if any(tag.lower() in title.lower() for tag in skip_tags):
                continue

            sealed_data.extend([
                {
                    "name": title,
                    "id": mmId,
                }
            ])

        # Exit loop condition: stop when there's no "next" page link
        nextPage = soup.find('li', attrs={"class": "page-next"})
        if not nextPage or "disabled" in nextPage.get("class", []):
            break

    print(f"Retrieved {len(sealed_data)} products")

    return sealed_data


def scgretaildownload(guid, page):
    header = {
        "X-HawkSearch-IgnoreTracking": "true",
        "Content-Type": "application/json",
    }

    facet = {}
    facet["product_type"] = ["Sealed"]
    facet["game"] = "Magic: The Gathering"

    payload = {}
    payload["PageNo"] = page
    payload["MaxPerPage"] = 96
    payload["clientguid"] = guid
    payload["FacetSelections"] = facet

    r = requests.post(
        "https://starcitygamesv2.searchapi-na.hawksearch.com/api/v2/search",
        json=payload, headers=header, timeout=(10, 60),
    )
    r.raise_for_status()
    return json.loads(r.content)


def scgbuylistdownload(bearer, offset, limit):
    header = {
        "Authorization": f"Bearer {bearer}",
        "Content-Type": "application/json",
    }

    payload = {}
    # price_category_id = 2 is sealed
    payload["filter"] = "game_id = 1 AND price_category_id = 2"
    payload["matchingStrategy"] = "all"
    payload["offset"] = offset
    payload["limit"] = limit
    payload["sort"] = ["name:asc", "set_name:asc", "finish:desc"]

    r = requests.post(
        "https://search.starcitygames.com/indexes/sell_list_products_v2/search",
        json=payload, headers=header, timeout=(10, 60),
    )
    r.raise_for_status()
    return json.loads(r.content)


def load_starcity(secret):
    retail_data = load_starcity_retail(secret)
    print(f"Retrieved {len(retail_data)} products from retail")

    buylist_data = load_starcity_buylist(secret)
    print(f"Retrieved {len(buylist_data)} products from buylist")

    retail_data.extend(x for x in buylist_data if x not in retail_data)
    print(f"Total {len(retail_data)} products")

    return retail_data


def load_starcity_retail(secret):
    guid = secret.get("scg_guid")
    sealed_data = []

    numOfPages = scgretaildownload(guid, 0)["Pagination"]["NofPages"]
    for page in range(1, numOfPages + 1):
        resp = scgretaildownload(guid, page)
        for result in resp["Results"]:
            title = result["Document"]["item_display_name"][0]
            subtitles = result["Document"].get("subtitle")
            if subtitles:
                title = f"{title} {subtitles[0]}"

            scgId = result["Document"]["hawk_child_attributes"][0]["variant_sku"][0]
            if not scgId.startswith("SLD-MTG"):
                continue

            sealed_data.extend([
                {
                    "name": title,
                    "id": scgId,
                }
            ])

    return sealed_data


def load_starcity_buylist(secret):
    bearer = secret.get("scg_bearer")
    sealed_data = []

    numOfElements = scgbuylistdownload(bearer, 0, 1)["estimatedTotalHits"]
    for page in range(0, numOfElements, 200):
        resp = scgbuylistdownload(bearer, page, 200)
        for result in resp["hits"]:
            title = result["name"]
            if result.get("subtitle"):
                title += " " + result.get("subtitle")

            scgId = result["variants"][0]["sku"]
            if not scgId.startswith("SLD-MTG"):
                continue

            sealed_data.extend([
                {
                    "name": title,
                    "id": scgId,
                }
            ])

    return sealed_data


def load_coolstuffinc(secret):
    skip_tags = [
        "Basic Land",
        "Bulk",
        "Card Box",
        "Complete Set (Mint/Near Mint Condition)",
        "Complete Set (Partially Sealed)",
        "CoolStuffInc.com",
        "D6 Dice",
        "Enamel Pin",
        "Factory Sealed Complete Set",
        "Grab Bag",
        "Japanese Booster",
        "Magic Rares",
        "Magic: The Gathering - New Player Deck",
        "Player's Guide",
        "Random Foil",
        "Russian Booster",
        "Set of 5 Dice",
        "Spindown Life",
        "Spinning Life Counter",
        "Token Pack",
        "Token Set",
        "Variety Pack",
    ]

    retail_data = load_coolstuffinc_retail(skip_tags)
    print(f"Retrieved {len(retail_data)} products from retail")

    try:
        buylist_data = load_coolstuffinc_buylist(skip_tags)
        print(f"Retrieved {len(buylist_data)} products from buylist")

        retail_data.extend(x for x in buylist_data if x not in retail_data)
        print(f"Total {len(retail_data)} products")
    except Exception as e:
        print(f"Exception for coolstuffinc: {repr(e)}")
        pass

    return retail_data


def load_coolstuffinc_retail(skip_tags):
    sealed_data = []

    page = 0
    while True:
        page += 1
        link = "https://www.coolstuffinc.com/sq/1556988?page=" + str(page)
        print(f"Parsing page {page}")

        header = {
            "User-Agent": "curl/8.6",
        }
        r = requests.get(link, headers=header, timeout=(10, 60))
        r.raise_for_status()
        soup = BeautifulSoup(r.content, 'html.parser')

        for div in soup.find_all('div', attrs={"class": "row product-search-row main-container"}):
            try:
                title = div.find('span', attrs={"itemprop": "name"}).get_text()
                productURL = div.find('link', attrs={"itemprop": "url"}).get("content")
            except Exception:
                continue

            if any(tag.lower() in title.lower() for tag in skip_tags):
                continue

            u = urlparse(productURL)
            csiId = u.path.removeprefix("/p/")

            sealed_data.extend([
                {
                    "name": title,
                    "id": csiId,
                }
            ])

        # Exit loop condition, only when the Next field has no future links
        nextPage = soup.find('span', attrs={"id": "nextLink"})
        if not nextPage or not nextPage.find('a'):
            break

    return sealed_data


def load_coolstuffinc_buylist(skip_tags):
    sealed_data = []

    header = {
        "User-Agent": "curl/8.6",
    }
    r = requests.get(
        "https://www.coolstuffinc.com/GeneratedFiles/SellList/Section-mtg.json",
        headers=header, timeout=(10, 60),
    )
    r.raise_for_status()
    buylist = json.loads(r.content)

    for product in buylist:
        if product.get("RarityName") != "Box":
            continue

        name = product.get("Name")

        if any(tag.lower() in name.lower() for tag in skip_tags):
            continue

        sealed_data.extend([
            {
                "name": name,
                "id": product.get("PID"),
            }
        ])

    return sealed_data


def get_abu_link(page, limit):
    return "https://data.abugames.com/solr/nodes/select?q=*:*&fq=%2Bcategory%3A%22Magic%20the%20Gathering%20Sealed%20Product%22%20-offline_item%3Atrue%20OR%20-title%3A%22STORE%22%20OR%20-title%3A%22AUCTION%22%20OR%20-title%3A%22OVERSTOCK%22%20%2Blanguage_magic_sealed_product%3A(%22English%22)&sort=display_title%20asc&wt=json&rows=" + str(limit) + "&start=" + str(page * limit)


def load_abugames(_):
    sealed_data = []

    skip_tags = [
        "VHS Video",
    ]

    page = 0
    limit = 40
    while True:
        print(f"Parsing page {page}")
        link = get_abu_link(page, limit)

        header = {
            "User-Agent": "curl/8.6",
        }
        r = requests.get(link, headers=header, timeout=(10, 60))
        r.raise_for_status()
        data = json.loads(r.content)
        response = data.get("response")

        docs = response.get("docs")
        if len(docs) == 0:
            break
        page += 1

        for product in docs:
            product_id = product.get("id")
            name = product.get("display_title")

            if product.get("language_magic_sealed_product")[0] != "English":
                continue

            if name.endswith("(Loose)"):
                added = False
                for i in range(len(sealed_data)):
                    if name.startswith(sealed_data[i].get("name")):
                        sealed_data[i]["name"] = name
                        sealed_data[i]["id"] = product_id
                        added = True
                if added:
                    continue

            if any(tag.lower() in name.lower() for tag in skip_tags):
                continue

            # some older products have outdated conditions
            if product.get("condition") != "NM":
                continue

            sealed_data.extend([
                {
                    "name": name,
                    "id": product_id,
                    "group": product.get("simple_title"),
                }
            ])

        if len(docs) < limit:
            break

    return sealed_data


def normalize_hareruya_name(name):
    """Reduce a raw Hareruya product title to the bare product name so it
    lines up with the mtgjson naming used by the other scrapers: normalize
    fullwidth characters, drop shipping notes, language tags and the Japanese
    quotation glyphs. The pack count (e.g. "(24Packs)") and the trailing [set
    code] tag are kept as they help later detection."""
    # Drop trademark/registered/copyright glyphs (mtgjson names omit them);
    # strip before NFKC so "™" is removed rather than folded to "TM".
    name = re.sub(r"[®™©℠]", "", name)
    # Fold fullwidth latin/digits/punctuation (e.g. "ｔｈ", "Deckｓ", "［...］")
    # down to ASCII; Japanese text is left untouched for the glyph stripping.
    name = unicodedata.normalize("NFKC", name)
    name = name.replace("*ships to domestic only", " ")
    # Bare quantity tokens like "1BOX"/"6BOX" (digit glued to BOX); the spaced
    # form "2015 BOX" is a real product name, so only strip the glued one.
    name = re.sub(r"\b\d+BOX\b", " ", name)
    # Keep the trailing [set code] tag(s) -- they aid detection -- and strip
    # every other bracket tag (e.g. language tags inside the title).
    trailing = ""
    m = re.search(r"((?:\s*\[[^\]]+\])+)\s*$", name)
    if m:
        trailing = " " + m.group(1).strip()
        name = name[:m.start()]
    name = re.sub(r"\[[^\]]*\]", " ", name)
    name = re.sub(r"【[^】]*】", " ", name)
    # Strip only parentheticals containing Japanese text (e.g. "(12個セット)");
    # keep English ones like pack counts, years and player names.
    name = re.sub(r"\([^)]*[぀-ヿ一-鿿][^)]*\)", " ", name)
    for ch in "《》『』「」":
        name = name.replace(ch, " ")
    return (re.sub(r"\s+", " ", name).strip() + trailing).strip()


# Hareruya's English titles drop the booster type, so Draft/Set/Play/Collector
# variants of a set share a name; the type only appears in the Japanese title.
HARERUYA_BOOSTER_TYPES = {
    "ドラフト": "Draft",
    "セット": "Set",
    "コレクター": "Collector",
    "プレイ": "Play",
    "ジャンプスタート": "Jumpstart",
}


def add_hareruya_booster_type(name, japanese_name):
    """Insert the booster type recovered from the Japanese title before
    'Booster' in the English name (unless it is already present), so same-named
    Draft/Set/Play/Collector variants become distinguishable."""
    if "Booster" not in name:
        return name
    match = re.search("(" + "|".join(HARERUYA_BOOSTER_TYPES) + r")・?ブースター", japanese_name)
    if not match:
        return name
    booster_type = HARERUYA_BOOSTER_TYPES[match.group(1)]
    if re.search(rf"\b{booster_type}\b", name):
        return name
    return name.replace("Booster", f"{booster_type} Booster", 1)


def hareruya_set_code(japanese_title):
    """The set code that ends a Japanese title, the one right on listings whose
    English title was copied from another product."""
    code = re.search(r"\[(\w+)\]\s*$", unicodedata.normalize("NFKC", japanese_title))
    return code[1].upper() if code else None


def hareruya_title(product):
    """The English title, unless the Japanese one is in Latin letters. The
    English field is often copied from another product and never corrected."""
    name = product.get("product_name_en", "").strip()
    japanese_title = product.get("product_name", "").strip()
    if name and japanese_title and not re.search("[ぁ-んァ-ヶ一-鿿]", japanese_title):
        return japanese_title
    return name


def load_hareruya(_):
    products = []

    # Hareruya lists the same product in several languages, encoding the
    # language as a tag in the name. Skip anything explicitly non-English;
    # English-default products often carry no language tag at all, so those
    # are kept.
    # Note: [JP]/[JPN] are NOT hard-excluded here. In the English title they
    # mark a Japan-region SKU, which is ambiguous -- it also applies to the
    # domestic-only SKU of English-language products. Those are resolved below
    # via the Japanese title, which states the language unambiguously.
    non_english_tags = [
        "[Japanese Ver.]",
        "[IT]", "[ITA]", "[Italian]", "[ITALY]", "(IT)",
        "[FR]", "[FRA]", "(FR)", "【FR】",
        "[DE]", "[GER]", "[German]", "(DE)",
        "[ES]", "[ESP]", "[SP]", "【SP】",
        "[SC]", "Simplified Chinese", "【SC】", "[CT]", "【CT】",
        "[KOR]",
    ]

    # Language markers that only appear in the Japanese title (the English
    # title is sometimes left untagged, e.g. Traditional Chinese boosters)
    non_english_jp_markers = [
        "繁体字",      # Traditional Chinese
        "簡体字",      # Simplified Chinese
        "中国語",      # Chinese
        "韓国語",      # Korean
        "イタリア語",  # Italian
        "フランス語",  # French
        "ドイツ語",    # German
        "スペイン語",  # Spanish
        "ポルトガル語",  # Portuguese
        "ロシア語",    # Russian
    ]

    # Sealed products live under the "Product Category > Sealed Product" tree,
    # which the site queries with the category_id 177:505 (parent:child).
    page = 0
    while True:
        page += 1
        link = (
            "https://www.hareruyamtg.com/en/products/search/unisearch_api"
            "?fq.category_id=177:505&fq.price=1~*&rows=60&page=" + str(page)
        )
        print(f"Parsing page {page}")

        header = {
            "User-Agent": "curl/8.6",
        }
        r = requests.get(link, headers=header, timeout=(10, 60))
        r.raise_for_status()
        docs = json.loads(r.content).get("response", {}).get("docs", [])

        # Exit loop condition: stop once a page returns no more products
        if not docs:
            break

        for product in docs:
            name = hareruya_title(product)
            if not name:
                continue

            if any(tag in name for tag in non_english_tags):
                continue

            # Some non-English products are only marked in the Japanese title
            # (e.g. 繁体字版 "Traditional Chinese" with an untagged English name)
            japanese_title = product.get("product_name", "")
            if any(marker in japanese_title for marker in non_english_jp_markers):
                continue

            # A JP/JPN region tag in the English title (ASCII [JP] or fullwidth
            # 【JP】 brackets) is ambiguous: it marks both Japanese-language
            # products and the Japan-domestic SKU of English products. The
            # Japanese title is authoritative, so keep such listings only when
            # it explicitly says English (英語版/【EN】).
            if re.search(r"\[JPN?\]|【JPN?】", name) and not (
                "英語版" in japanese_title or "【EN】" in japanese_title
            ):
                continue

            # Empty boxes are packaging collectibles, not real sealed products
            if "empty box" in name.lower():
                continue

            # Skip the 4th Edition Black Border variant (not tracked separately)
            if "4EDBB" in name:
                continue

            # Skip PSA-graded items (e.g. "... PSA9") -- graded collectibles
            if re.search(r"\bPSA\s?(?:10|[0-9])\b", name):
                continue

            name = normalize_hareruya_name(name)
            if not name:
                continue

            japanese_name = product.get("product_name", "")
            name = add_hareruya_booster_type(name, japanese_name)

            # The language is only in the Japanese title. 日本語版 reliably means
            # Japanese; 【JP】 alone is ambiguous (it also marks Japan-region SKUs
            # of English-only products), so the two are handled differently below.
            has_english = "英語版" in japanese_name or "【EN】" in japanese_name
            products.append({
                "name": name,
                "id": product["product"],
                "group": hareruya_set_code(japanese_name),
                "japanese_lang": "日本語版" in japanese_name and not has_english,
                "japanese_region": "【JP】" in japanese_name and not has_english,
            })

    # Drop anything explicitly Japanese-language (日本語版) outright. For the
    # ambiguous 【JP】-only listings, drop them only when an English/neutral
    # listing of the same name exists, so English-only products keep their SKU.
    known_english = {
        p["name"] for p in products
        if not (p["japanese_lang"] or p["japanese_region"])
    }
    sealed_data = [
        {"name": p["name"], "id": p["id"], "group": p["group"]}
        for p in products
        if not (p["japanese_lang"]
                or (p["japanese_region"] and p["name"] in known_english))
    ]

    print(f"Retrieved {len(sealed_data)} products")

    return sealed_data


providers_dict = {
    "cardKingdom": {
        "identifier": "cardKingdomId",
        "load_func": load_cardkingdom,
    },
    "tcgplayer": {
        "identifier": "tcgplayerProductId",
        "preload_func": preload_tcgplayer,
        "load_func": load_tcgplayer,
        "auth": ["client_id", "client_secret"],
    },
    "cardMarket": {
        "identifier": "mcmId",
        "load_func": load_cardmarket,
    },
    "cardTrader": {
        "identifier": "cardtraderId",
        "load_func": load_cardtrader,
        "auth": ["ct_token"],
    },
    "miniaturemarket": {
        "identifier": "miniaturemarketId",
        "load_func": load_miniaturemarket,
    },
    "starcitygames": {
        "identifier": "scgId",
        "load_func": load_starcity,
        "auth": ["scg_guid", "scg_bearer"],
    },
    "coolstuffinc": {
        "identifier": "csiId",
        "load_func": load_coolstuffinc,
    },
    "abugames": {
        "identifier": "abuId",
        "load_func": load_abugames,
    },
    "hareruya": {
        "identifier": "hareruyaId",
        "load_func": load_hareruya,
    },
}


def main(secret):
    # Load any prerequisite data (auth or similar)
    for provider in providers_dict.values():
        if provider.get("disabled") or provider.get("preload_func") is None:
            continue
        provider["preload_func"](secret)

    # Set up known product objects
    with open("data/ignore.yaml") as ignore_file:
        ignore = yaml.safe_load(ignore_file)

    ids = dict()
    # The set file each known id is in, and the queue entries by id
    known_stems = {key: defaultdict(set) for key in providers_dict}
    queued = {}
    cardtrader_ids = defaultdict(set)
    review_path = Path("data/review.yaml")
    if review_path.exists():
        with review_path.open() as review_file:
            reviews = yaml.safe_load(review_file) or {}
    else:
        reviews = {}

    # Set up the list of ids and items to review for each provider
    for key, provider in providers_dict.items():
        provider_ids = set()
        if ignore.get(key):
            provider_ids = set(str(x) for x in ignore[key].keys())
        ids[key] = provider_ids
        reviews.setdefault(key, {})

    # Load data from the known products. Re-saving each set keeps the files normalised.
    for stem in sealed_yaml.set_stems():
        loaded_data = sealed_yaml.load_set(stem)
        sealed_yaml.save_set(stem, loaded_data)

        # For each provider, load every known id
        for key, provider in providers_dict.items():
            if provider.get("disabled"):
                continue
            found = {
                str(p["identifiers"][provider["identifier"]])
                for p in loaded_data["products"].values()
                if "identifiers" in p and p["identifiers"].get(provider["identifier"])
            }
            ids[key].update(found)
            for identifier in found:
                known_stems[key][identifier].add(stem)

    # Update all the ids
    for key, provider in providers_dict.items():
        if provider.get("disabled"):
            continue
        try:
            products = provider["load_func"](secret)
        except Exception as e:
            print(f"Could not load provider {key}")
            print(repr(e))
            # Keep the previous queue when this provider is unavailable.
            continue

        # The set files holding what the store files under each of its sets
        group_stems = defaultdict(set)
        for product in products:
            if product.get("group") is not None:
                group_stems[product["group"]].update(known_stems[key].get(str(product["id"]), ()))
            for link in (product.get("links") or {}).items():
                cardtrader_ids[link].add(str(product["id"]))

        # Refresh only providers that were actually loaded successfully.
        reviews[key] = {}
        for product in products:
            if str(product["id"]) in ids[key]:
                continue

            prod_name = product["name"]
            i = 0
            while prod_name in reviews[key]:
                i = i + 1
                prod_name = product["name"] + " " + str(i)
            reviews[key][prod_name] = {
                "identifiers": {provider["identifier"]: str(product["id"])},
                "category": "UNKNOWN",
                "subtype": "UNKNOWN"
            }
            ids[key].add(str(product["id"]))
            queued[provider["identifier"], str(product["id"])] = reviews[key][prod_name]
            stems = group_stems.get(product.get("group"))
            if stems:
                reviews[key][prod_name]["sets"] = sorted(stems)
            if product.get("links"):
                reviews[key][prod_name]["links"] = dict(product["links"])
            if product.get("releaseDate") is not None:
                try:
                    date_obj = datetime.strptime(product["releaseDate"], "%Y-%m-%dT%H:%M:%S")
                except Exception:
                    date_obj = datetime.strptime(product["releaseDate"], "%Y-%m-%d %H:%M:%S")
                    pass
                reviews[key][prod_name]["release_date"] = date_obj.strftime("%Y-%m-%d")

    # CardTrader's links read backwards: a queued TCGplayer or Cardmarket listing
    # is the product of the one CardTrader listing that names it
    for link, identifiers in cardtrader_ids.items():
        if link in queued and len(identifiers) == 1:
            queued[link].setdefault("links", {})["cardtraderId"] = next(iter(identifiers))

    # Dump new products into the review section
    with atomic_write('data/review.yaml') as yfile:
        yaml.safe_dump(reviews, yfile, allow_unicode=True)


if __name__ == "__main__":
    # Optional --<scraper> flags restrict the run to those scrapers and skip
    # the rest. Pull them out before parsing the auth blob so its existing
    # parsing stays intact.
    selected = set()
    auth_args = []
    for arg in sys.argv[1:]:
        if arg.startswith("--"):
            name = arg[2:]
            if name not in providers_dict:
                print(f"Unknown scraper '{arg}'. Available: {', '.join(sorted(providers_dict))}")
                sys.exit(1)
            selected.add(name)
        else:
            auth_args.append(arg)

    secret = {}

    try:
        secret = json.loads(" ".join(auth_args)[1:-1])
    except Exception:
        print("Unable to parse auth - only non-authenticated requests will succeed")

    # When specific scrapers are requested, skip all the others
    if selected:
        for key in providers_dict:
            if key not in selected:
                providers_dict[key]["disabled"] = True

    for key, provider in providers_dict.items():
        if provider.get("auth") and not all(auth_key in secret for auth_key in provider.get("auth")):
            print(f"{key} is disabled due missing auth")
            providers_dict[key]["disabled"] = True

    main(secret)
