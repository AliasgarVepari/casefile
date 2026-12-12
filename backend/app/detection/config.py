from dataclasses import dataclass


@dataclass(frozen=True)
class DetectionConfig:
    """Every threshold and time window the rules use.

    Windows are compressed to match the demo, where a scenario plays out in 20 to 40 seconds.
    On a real platform they would be hours or days.
    """

    # R1 low-trade cash-out: a withdrawal of at least `min_withdrawal_share` of what was
    # deposited in the window, by an account whose trading stakes came to less than
    # `max_turnover` times those deposits. Below `low_turnover` counts as almost no trading.
    r1_window_s: float = 60.0
    r1_min_withdrawal_share: float = 0.5
    r1_max_turnover: float = 1.0
    r1_low_turnover: float = 0.1

    # R2 linked new accounts: at least `min_accounts` accounts using one device, address or
    # payment instrument within the window, one of them new. A `ring_size` of accounts that
    # all collected a signup bonus is the full pattern.
    r2_window_s: float = 300.0
    r2_min_accounts: int = 2
    r2_ring_size: int = 3

    # R3 mirror trading: two accounts opening opposite trades on the same symbol with the
    # same stake within `pair_gap_s`, at least `min_pairs` times within the window.
    r3_pair_gap_s: float = 2.0
    r3_window_s: float = 120.0
    r3_min_pairs: int = 3

    # R4 card testing: a successful deposit after at least `min_failures` failed ones within
    # the window. `distinct_instruments` different instruments among them is the full pattern.
    r4_window_s: float = 60.0
    r4_min_failures: int = 3
    r4_distinct_instruments: int = 3

    # R5 account takeover: a withdrawal within the window after a login from a device or
    # country the account is not known for.
    r5_window_s: float = 120.0

    @property
    def longest_window_s(self) -> float:
        return max(
            self.r1_window_s, self.r2_window_s, self.r3_window_s, self.r4_window_s, self.r5_window_s
        )
