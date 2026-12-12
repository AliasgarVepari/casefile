import logging

from app.bus.base import EventBus
from app.bus.topics import ACCOUNTS, EVENTS, FLAGS
from app.detection.detector import Detector

logger = logging.getLogger(__name__)


class DetectionWorker:
    """Feeds every event to the detector and publishes the flags it raises.

    A lossless subscriber: it must see every event, so publishers wait for it rather than have
    it skip any. It also learns the profile of each account opened while it runs.
    """

    def __init__(self, bus: EventBus, detector: Detector) -> None:
        self.detector = detector
        self.events_seen = 0
        self._bus = bus
        self._events = bus.subscribe(EVENTS, name="detection")
        self._accounts = bus.subscribe(ACCOUNTS, name="detection-accounts")

    async def run_events(self) -> None:
        async for event in self._events:
            self.events_seen += 1
            try:
                flags = self.detector.process(event)
            except Exception:
                # A stopped lossless consumer would eventually block every publisher.
                logger.exception("detection failed on event %s", event.event_id)
                continue
            for flag in flags:
                await self._bus.publish(FLAGS, flag)

    async def run_accounts(self) -> None:
        async for account in self._accounts:
            self.detector.know([account])
