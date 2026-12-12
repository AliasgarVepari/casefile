"""Synthetic customers. Nothing here is taken from, or modelled on, a real person."""

import random
from collections.abc import Callable
from datetime import datetime, timedelta

from app.domain.accounts import Account, BehaviourProfile, PaymentInstrument
from app.domain.clock import Clock, utcnow
from app.domain.events import PaymentMethod

# Names are nonsense words on purpose, so nobody can mistake an account for a real customer.
FIRST_NAMES = (
    "Zib", "Quill", "Mibble", "Norp", "Tazzle", "Orlo", "Bixby", "Wumbo", "Dweezle", "Snib",
    "Plonk", "Gribble", "Yonk", "Fizz", "Marb", "Tolliver", "Squee", "Blip", "Juniper", "Krumb",
    "Lollo", "Pim", "Vex", "Wibbly", "Zanzo", "Oddny", "Flim", "Grommet", "Hobnob", "Izzle",
    "Jinx", "Kazoo", "Limpet", "Mumble", "Noodle", "Pogo", "Quibble", "Rumpus", "Skittle", "Twig",
)  # fmt: skip
LAST_NAMES = (
    "Fizzlewick", "Snorkelby", "Wobbleton", "Bumblesnoot", "Crumplehorn", "Noodlewhisk",
    "Plimsolworth", "Quagglemire", "Dinglehopper", "Fluffernut", "Gigglesworth", "Hootenanny",
    "Jellybottom", "Knickerbock", "Lumpkinshire", "Mufflepuff", "Niffleworth", "Oddsocks",
    "Picklewidget", "Quibblesnatch", "Rumblefizz", "Snugglethorpe", "Tiddlywink", "Umberwhistle",
    "Vandersnoot", "Wigglesby", "Yammerstein", "Zigglefloss", "Bafflegab", "Clatterbuck",
    "Dumblewomp", "Flapdoodle", "Gobsmackle", "Hullabaloo", "Kerfuffleton", "Malarkey",
    "Pumpernick", "Skedaddle", "Thingamabob", "Whatchamacall",
)  # fmt: skip

COUNTRIES = ("GB", "DE", "FR", "ES", "BR", "MX", "ZA", "NG", "KE", "IN", "ID", "MY", "AE", "AU")
_COUNTRY_WEIGHTS = (10, 9, 8, 7, 10, 6, 8, 9, 6, 10, 8, 6, 5, 5)

_PROFILES = tuple(BehaviourProfile)
_PROFILE_WEIGHTS = {
    BehaviourProfile.DORMANT: 15,
    BehaviourProfile.CASUAL: 55,
    BehaviourProfile.ACTIVE: 25,
    BehaviourProfile.HIGH_ROLLER: 5,
}

# Payment method, fingerprint prefix, relative frequency.
_METHODS: tuple[tuple[PaymentMethod, str, int], ...] = (
    ("card", "card", 60),
    ("ewallet", "wallet", 25),
    ("bank_transfer", "bank", 10),
    ("crypto", "crypto", 5),
)


class AccountFactory:
    """Makes accounts that never share a name, device, IP address or payment instrument.

    Sharing is a fraud signal, so ordinary accounts must not share by accident. Scenarios that
    need shared devices or instruments build them deliberately.
    """

    def __init__(self, rng: random.Random, clock: Clock = utcnow) -> None:
        self._rng = rng
        self._clock = clock
        self._next_number = 1
        self._used: set[str] = set()
        self._names_made = 0

    def generate(self, count: int) -> list[Account]:
        """An established population: accounts that signed up between a day and two years ago."""
        now = self._clock()
        day = 86_400
        return [
            self.make(now - timedelta(seconds=self._rng.uniform(day, 730 * day)))
            for _ in range(count)
        ]

    def new_id(self) -> str:
        """The next account ID, never handed out before."""
        account_id = f"acc_{self._next_number:06d}"
        self._next_number += 1
        return account_id

    def make(self, signed_up_at: datetime) -> Account:
        rng = self._rng
        account_id = self.new_id()
        country_index = rng.choices(range(len(COUNTRIES)), _COUNTRY_WEIGHTS)[0]
        instruments = tuple(self._instrument() for _ in range(rng.choice((1, 1, 2))))
        return Account(
            account_id=account_id,
            display_name=self._name(),
            country=COUNTRIES[country_index],
            signed_up_at=signed_up_at,
            home_ip=self._ip(country_index),
            devices=tuple(self.fingerprint("dev") for _ in range(rng.choice((1, 1, 1, 2)))),
            instruments=instruments,
            profile=rng.choices(_PROFILES, [_PROFILE_WEIGHTS[p] for p in _PROFILES])[0],
        )

    def fingerprint(self, prefix: str) -> str:
        """A new opaque fingerprint such as card_fp_8f2a11, never handed out before."""
        return self._unique(lambda: f"{prefix}_fp_{self._rng.getrandbits(24):06x}")

    def instrument(self, method: PaymentMethod) -> PaymentInstrument:
        """A new payment instrument of this kind, never handed out before."""
        prefix = next(prefix for name, prefix, _ in _METHODS if name == method)
        return PaymentInstrument(fingerprint=self.fingerprint(prefix), method=method)

    def address(self, country: str) -> str:
        """A new IP address in this country, never handed out before."""
        return self._ip(COUNTRIES.index(country))

    def _instrument(self) -> PaymentInstrument:
        method, _, _ = self._rng.choices(_METHODS, [weight for *_, weight in _METHODS])[0]
        return self.instrument(method)

    def _ip(self, country_index: int) -> str:
        # Private address space: these can never be a real customer's address.
        rng = self._rng
        return self._unique(
            lambda: f"10.{country_index + 1}.{rng.randrange(256)}.{rng.randrange(1, 255)}"
        )

    def _name(self) -> str:
        def make() -> str:
            return f"{self._rng.choice(FIRST_NAMES)} {self._rng.choice(LAST_NAMES)}"

        # Names repeat only once every combination has been used.
        if self._names_made >= len(FIRST_NAMES) * len(LAST_NAMES):
            return make()
        self._names_made += 1
        return self._unique(make)

    def _unique(self, make: Callable[[], str]) -> str:
        while True:
            value = make()
            if value not in self._used:
                self._used.add(value)
                return value
