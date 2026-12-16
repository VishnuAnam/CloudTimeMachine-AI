import json
import os
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

API_BASE_URL = os.getenv("CTM_API_BASE_URL", "http://api:8100").rstrip("/")
POLL_INTERVAL_SECONDS = int(os.getenv("CTM_POLL_INTERVAL_SECONDS", "10"))
REQUEST_TIMEOUT_SECONDS = 3

previous_state = {}
pending_events = []


def check_health(path):
    try:
        with urlopen(
            f"{API_BASE_URL}{path}",
            timeout=REQUEST_TIMEOUT_SECONDS,
        ) as response:
            return response.status == 200
    except (URLError, TimeoutError, OSError):
        return False


def make_event(service_name, healthy):
    state = "recovered" if healthy else "unavailable"
    severity = "info" if healthy else "warning"

    return {
        "service_name": service_name,
        "event_type": f"health_check_{state}",
        "severity": severity,
        "description": (
            f"{service_name} health check recovered."
            if healthy
            else f"{service_name} health check is unavailable."
        ),
    }


def observe_state(service_name, healthy):
    previous = previous_state.get(service_name)

    if previous is None:
        previous_state[service_name] = healthy
        if not healthy:
            pending_events.append(make_event(service_name, healthy))
        return

    if previous != healthy:
        previous_state[service_name] = healthy
        pending_events.append(make_event(service_name, healthy))


def send_event(event):
    body = json.dumps(event).encode("utf-8")
    request = Request(
        f"{API_BASE_URL}/events",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return response.status == 201
    except (URLError, TimeoutError, OSError):
        return False


def flush_pending_events():
    while pending_events:
        if not send_event(pending_events[0]):
            return
        event = pending_events.pop(0)
        print(f"Recorded health transition: {event['service_name']} / {event['event_type']}")


def collect_once():
    api_healthy = check_health("/health")
    observe_state("api", api_healthy)

    # Only check database health when the API is responding, so an API outage
    # is not misreported as a database outage.
    if api_healthy:
        database_healthy = check_health("/db-health")
        observe_state("database", database_healthy)

    flush_pending_events()


def main():
    while True:
        try:
            collect_once()
        except Exception as error:
            print(f"Health collection error: {error}")

        time.sleep(POLL_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()