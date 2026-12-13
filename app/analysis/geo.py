import re
import unicodedata

COUNTRY_CURRENCY_MAP = {
    "us": "USD", "gb": "GBP", "in": "INR", "ca": "CAD", "au": "AUD",
    "de": "EUR", "fr": "EUR", "nl": "EUR", "es": "EUR", "it": "EUR",
    "at": "EUR", "be": "EUR", "sg": "SGD", "nz": "NZD", "br": "BRL",
    "pl": "PLN", "za": "ZAR", "ch": "CHF", "mx": "MXN",
}

COUNTRIES = {
    "in": "india", "gb": "uk|u k|united kingdom|great britain|britain",
    "us": "usa|u s|u s a|united states|united states of america",
    "ca": "canada", "au": "australia", "sg": "singapore", "nz": "new zealand", "de": "germany|deutschland",
    "fr": "france", "nl": "netherlands|the netherlands", "es": "spain|espana", "it": "italy|italia",
    "at": "austria", "be": "belgium", "br": "brazil|brasil", "pl": "poland|polska",
    "za": "south africa", "ch": "switzerland", "mx": "mexico",
}
MARKETS = {
    "in": "pune|mumbai|bombay|navi mumbai|bangalore|bengaluru|delhi|new delhi|noida|gurgaon|gurugram|hyderabad|chennai|"
          "kolkata|ahmedabad|surat|jaipur|kochi|indore|lucknow|nagpur|maharashtra|karnataka|telangana|tamil nadu|"
          "kerala|gujarat|rajasthan|haryana|uttar pradesh|west bengal|madhya pradesh",
    "gb": "london|manchester|birmingham|edinburgh|glasgow|leeds|bristol|liverpool|cambridge|oxford|cardiff|belfast|"
          "england|scotland|wales|northern ireland",
    "us": "austin|texas|san francisco|san jose|los angeles|san diego|california|new york|nyc|seattle|washington|"
          "boston|massachusetts|chicago|illinois|atlanta|georgia|miami|florida|denver|colorado|boise|idaho|"
          "portland|oregon|dallas|houston|philadelphia|pennsylvania",
    "ca": "toronto|vancouver|montreal|ottawa|calgary|edmonton|waterloo|ontario|quebec|british columbia|alberta",
    "au": "sydney|melbourne|brisbane|perth|adelaide|canberra|new south wales|victoria|queensland|western australia",
    "de": "berlin|munich|munchen|hamburg|frankfurt|stuttgart|cologne",
    "fr": "paris|lyon|marseille|toulouse", "nl": "amsterdam|rotterdam|utrecht|eindhoven|the hague",
    "es": "madrid|barcelona|valencia|seville", "it": "rome|roma|milan|milano|turin",
    "at": "vienna|wien|graz", "be": "brussels|antwerp|ghent", "pl": "warsaw|krakow|wroclaw|gdansk",
    "nz": "auckland|wellington|christchurch", "br": "sao paulo|rio de janeiro|brasilia",
    "za": "johannesburg|cape town|pretoria", "ch": "zurich|geneva|basel|bern", "mx": "mexico city|guadalajara|monterrey",
}
_COUNTRY_NAMES = {name: code for code, names in COUNTRIES.items() for name in names.split("|")}
_COUNTRY_CODES = _COUNTRY_NAMES | {code: code for code in COUNTRY_CURRENCY_MAP}
_MARKET_CODES = {name: code for code, names in MARKETS.items() for name in names.split("|")}
_MARKET_NAMES = sorted(_MARKET_CODES, key=len, reverse=True)
_SCOPE_PREFIX = re.compile(r"^(?:remote(?: in| from)?|country wide|countrywide|nationwide|across|all(?: of)?|anywhere in)(?: |$)")


def _place_name(text: str) -> str:
    letters = "".join(char for char in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(char))
    return _SCOPE_PREFIX.sub("", " ".join(re.findall(r"[^\W_]+", letters)))


def resolve_country_and_currency(location: str, country_code: str, currency: str,
                                 user_explicit_currency: str | None) -> tuple[str, str]:
    """Correct recognized geography while honoring a user-selected reporting currency."""
    parts = [_place_name(part) for part in re.split(r"[,();]", location)]
    country = next((_COUNTRY_CODES[part] for part in reversed(parts) if part in _COUNTRY_CODES), None)
    if country is None:
        # A qualified name such as London, Ontario takes precedence over a bare city match.
        for part in reversed(parts):
            country = _MARKET_CODES.get(part)
            if country is None:
                country = next((code for name, code in _COUNTRY_NAMES.items() if part.endswith(f" {name}")), None)
            if country is None:
                country = next((_MARKET_CODES[name] for name in _MARKET_NAMES if f" {name} " in f" {part} "), None)
            if country:
                break
    country = country or country_code
    return country, user_explicit_currency or COUNTRY_CURRENCY_MAP.get(country, currency)


def is_countrywide_location(location: str, country_code: str) -> bool:
    name = _place_name(location)
    return not name or name in {"anywhere", "national"} or _COUNTRY_CODES.get(name) == country_code
