from monitoring import event_collector


def test_first_healthy_sample_sets_baseline_without_event(monkeypatch):
    monkeypatch.setattr(event_collector, "previous_state", {})
    monkeypatch.setattr(event_collector, "pending_events", [])

    event_collector.observe_state("api", True)

    assert event_collector.previous_state == {"api": True}
    assert event_collector.pending_events == []


def test_only_health_transitions_queue_events(monkeypatch):
    monkeypatch.setattr(event_collector, "previous_state", {})
    monkeypatch.setattr(event_collector, "pending_events", [])

    event_collector.observe_state("api", True)
    event_collector.observe_state("api", False)
    event_collector.observe_state("api", False)
    event_collector.observe_state("api", True)

    assert [event["event_type"] for event in event_collector.pending_events] == [
        "health_check_unavailable",
        "health_check_recovered",
    ]
    assert [event["severity"] for event in event_collector.pending_events] == [
        "warning",
        "info",
    ]


def test_database_is_not_checked_when_api_is_down(monkeypatch):
    monkeypatch.setattr(event_collector, "previous_state", {})
    monkeypatch.setattr(event_collector, "pending_events", [])

    checked_paths = []
    monkeypatch.setattr(
        event_collector,
        "check_health",
        lambda path: checked_paths.append(path) or False,
    )
    monkeypatch.setattr(
        event_collector,
        "flush_pending_events",
        lambda: None,
    )

    event_collector.collect_once()

    assert checked_paths == ["/health"]


def test_database_failure_event_is_sent_after_api_responds(monkeypatch):
    monkeypatch.setattr(
        event_collector,
        "previous_state",
        {"api": True, "database": True},
    )
    monkeypatch.setattr(event_collector, "pending_events", [])

    health_results = {
        "/health": True,
        "/db-health": False,
    }
    monkeypatch.setattr(
        event_collector,
        "check_health",
        lambda path: health_results[path],
    )

    sent_events = []
    monkeypatch.setattr(
        event_collector,
        "send_event",
        lambda event: sent_events.append(event) or True,
    )

    event_collector.collect_once()

    assert len(sent_events) == 1
    assert sent_events[0]["service_name"] == "database"
    assert sent_events[0]["event_type"] == "health_check_unavailable"
    assert event_collector.pending_events == []


def test_event_stays_queued_when_api_cannot_store_it(monkeypatch):
    event = event_collector.make_event("database", False)
    monkeypatch.setattr(event_collector, "pending_events", [event])
    monkeypatch.setattr(
        event_collector,
        "send_event",
        lambda pending: False,
    )

    event_collector.flush_pending_events()

    assert event_collector.pending_events == [event]