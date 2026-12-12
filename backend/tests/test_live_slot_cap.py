"""A dead spot must not keep occupying a concurrent-live seat."""

from app.models.enums import IngestNodeStatus
from app.services.ingest_nodes import node_occupies_live_slot


def test_a_terminated_spot_does_not_hold_a_live_seat() -> None:
    assert node_occupies_live_slot(IngestNodeStatus.READY)
    assert node_occupies_live_slot(IngestNodeStatus.STARTING)
    assert node_occupies_live_slot(IngestNodeStatus.DRAINING)
    assert not node_occupies_live_slot(IngestNodeStatus.TERMINATED)
    assert not node_occupies_live_slot(IngestNodeStatus.LOST)
    assert not node_occupies_live_slot(None)
