from app.store.writer import RateMeter


class Ticker:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_the_rate_is_the_count_over_the_window() -> None:
    time = Ticker()
    meter = RateMeter(window_s=10, now=time)

    for _ in range(30):
        meter.mark()
        time.now += 0.2  # five a second for six seconds

    assert meter.rate() == 3.0  # 30 in the last 10 s


def test_old_marks_fall_out_of_the_window() -> None:
    time = Ticker()
    meter = RateMeter(window_s=10, now=time)
    for _ in range(20):
        meter.mark()

    time.now += 10.5

    assert meter.rate() == 0.0


def test_an_unused_meter_reads_zero() -> None:
    assert RateMeter().rate() == 0.0
