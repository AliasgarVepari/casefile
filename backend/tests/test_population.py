import random
import re
from collections import Counter

from app.simulator import AccountFactory
from app.simulator.population import COUNTRIES, FIRST_NAMES, LAST_NAMES
from tests.helpers import FakeClock

FINGERPRINT = re.compile(r"^(card|wallet|bank|crypto)_fp_[0-9a-f]{6}$")
METHOD_PREFIX = {"card": "card", "ewallet": "wallet", "bank_transfer": "bank", "crypto": "crypto"}


def population(clock: FakeClock, seed: int = 1, size: int = 200):
    return AccountFactory(random.Random(seed), clock).generate(size)


def test_generates_the_requested_number_of_distinct_accounts(clock: FakeClock) -> None:
    accounts = population(clock)

    assert len(accounts) == 200
    assert len({a.account_id for a in accounts}) == 200


def test_the_same_seed_gives_the_same_population(clock: FakeClock) -> None:
    assert population(clock, seed=7) == population(clock, seed=7)
    assert population(clock, seed=7) != population(clock, seed=8)


def test_names_are_built_from_obviously_fictional_words_and_are_unique(clock: FakeClock) -> None:
    accounts = population(clock)

    for account in accounts:
        first, last = account.display_name.split(" ")
        assert first in FIRST_NAMES and last in LAST_NAMES
    assert len({a.display_name for a in accounts}) == len(accounts)


def test_ordinary_accounts_share_no_device_ip_or_instrument(clock: FakeClock) -> None:
    accounts = population(clock)

    devices = Counter(d for a in accounts for d in a.devices)
    ips = Counter(a.home_ip for a in accounts)
    instruments = Counter(i.fingerprint for a in accounts for i in a.instruments)

    assert max(devices.values()) == 1
    assert max(ips.values()) == 1
    assert max(instruments.values()) == 1


def test_instruments_are_opaque_fingerprints_that_match_their_method(clock: FakeClock) -> None:
    for account in population(clock):
        assert account.instruments
        for instrument in account.instruments:
            match = FINGERPRINT.match(instrument.fingerprint)
            assert match, instrument.fingerprint
            assert match.group(1) == METHOD_PREFIX[instrument.method]


def test_every_account_has_a_device_and_signed_up_in_the_past(clock: FakeClock) -> None:
    for account in population(clock):
        assert account.devices
        assert account.signed_up_at < clock()


def test_the_population_mixes_countries_and_behaviour_profiles(clock: FakeClock) -> None:
    accounts = population(clock)

    assert len({a.country for a in accounts}) >= 5
    assert len({a.profile for a in accounts}) == 4


def test_an_address_can_be_made_for_a_chosen_country(clock: FakeClock) -> None:
    factory = AccountFactory(random.Random(1), clock)
    home = factory.generate(50)

    addresses = [factory.address("BR") for _ in range(20)]

    assert len(set(addresses)) == 20
    assert not set(addresses) & {a.home_ip for a in home}
    assert all(a.startswith("10.") for a in addresses)
    # The second number encodes the country, as it does for home addresses.
    country_number = str(COUNTRIES.index("BR") + 1)
    assert {a.split(".")[1] for a in addresses} == {country_number}
    assert all(a.home_ip.split(".")[1] == str(COUNTRIES.index(a.country) + 1) for a in home)


def test_an_instrument_can_be_made_for_a_chosen_method(clock: FakeClock) -> None:
    factory = AccountFactory(random.Random(1), clock)

    instrument = factory.instrument("crypto")

    assert instrument.method == "crypto"
    assert FINGERPRINT.match(instrument.fingerprint)
    assert instrument.fingerprint.startswith("crypto_fp_")
    assert factory.instrument("crypto") != instrument
