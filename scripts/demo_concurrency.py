"""Live concurrency demo against the running stack.

Sends simultaneous requests to the API and prints what each one got, so the guarantees
that pytest proves can also be watched on a real deployment. Every run creates its own
trip, so it can be repeated and never touches the seeded demo trip.

Run with `make demo-concurrency` (the API container executes it; standard library only).
"""

import json
import os
import sys
import threading
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

API = os.environ.get("DEMO_API_URL", "http://localhost:8000")
PARALLEL = 5


def call(method, path, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def at_once(requests):
    """Releases every request at the same moment, so they really overlap in the API."""
    barrier = threading.Barrier(len(requests))

    def run(args):
        barrier.wait()
        return call(*args)

    with ThreadPoolExecutor(len(requests)) as pool:
        return list(pool.map(run, requests))


def describe(status, body):
    if status >= 400:
        return f"{status} {body.get('code')}: {body.get('message')}"
    return str(status)


def expect(ok, message):
    print(f"  {'PASS' if ok else 'FAIL'}  {message}")
    return ok


def login(username):
    status, body = call("POST", "/auth/login", body={"username": username, "password": f"{username}-demo"})
    if status != 200:
        sys.exit(f"Cannot sign in as {username} ({status}); is the stack seeded? Run `make up`.")
    return body["access_token"]


def main():
    organizer, editor = login("organizer"), login("editor")
    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    status, trip = call(
        "POST",
        "/trips",
        organizer,
        {
            "name": f"Concurrency demo {stamp}",
            "destinations": ["San Pedro de Atacama"],
            "starts_on": "2031-03-10",
            "ends_on": "2031-03-13",
            "travelers": 2,
            "budget_amount": "2500.00",
        },
    )
    assert status == 201, (status, trip)
    trip_path = f"/trips/{trip['id']}"
    status, _ = call(
        "POST",
        f"{trip_path}/members",
        organizer,
        {"username": "editor", "role": "editor", "expected_version": trip["version"]},
    )
    assert status == 201, status
    print(f"Created trip '{trip['name']}' ({trip['id']}) with organizer and editor.\n")

    status, search = call("POST", f"{trip_path}/search", organizer, {"category": "accommodation"})
    offers = [
        offer
        for group in search["results"]
        for offer in group["offers"]
        # Adobe Lodge changes price on its second read, which would turn this into a price demo.
        if offer["available"] and "Adobe" not in offer["title"]
    ]
    if len(offers) < 2:
        sys.exit(f"The search returned too few offers ({status}); check the provider mock.")
    _, current = call("GET", trip_path, organizer)
    version = current["version"]
    results = []

    print(f"1. Lost update: {PARALLEL} itinerary adds, organizer and editor, all on version {version}")
    responses = at_once(
        [
            ("POST", f"{trip_path}/items", (organizer, editor)[i % 2], {"offer_id": offers[i % len(offers)]["id"], "expected_version": version})
            for i in range(PARALLEL)
        ]
    )
    for status, body in responses:
        print(f"     {describe(status, body)}")
    _, itinerary = call("GET", f"{trip_path}/items", organizer)
    statuses = Counter(status for status, _ in responses)
    results.append(expect(statuses[201] == 1 and statuses[409] == PARALLEL - 1, "exactly one saved, the rest got 409 VERSION_CONFLICT"))
    results.append(expect(len(itinerary["items"]) == 1, f"the itinerary holds {len(itinerary['items'])} item"))
    item = itinerary["items"][0]

    print(f"\n2. Double click: the same booking intent sent {PARALLEL} times at once")
    _, review = call("POST", f"{trip_path}/items/{item['id']}/booking-review", organizer)
    terms = {
        "item_id": item["id"],
        "offer_id": review["offer"]["id"],
        "revision": review["offer"]["revision"],
        "price": review["offer"]["price"],
    }
    intent = {"intent_id": str(uuid.uuid4()), **terms}
    responses = at_once([("POST", f"{trip_path}/bookings", organizer, intent)] * PARALLEL)
    for status, body in responses:
        print(f"     {describe(status, body)}  booking {body.get('id')}  {body.get('status', '')}")
    ids = {body.get("id") for status, body in responses if status < 400}
    results.append(expect(len(ids) == 1, "every response names the same booking (one 202, the rest 200)"))

    print("\n3. Organizer and editor book the same unbooked item at once (separate attempts)")
    used = item["offer"]["id"]
    other = next(offer for offer in offers if offer["id"] != used)
    status, itinerary = call("POST", f"{trip_path}/items", organizer, {"offer_id": other["id"], "expected_version": itinerary["trip_version"]})
    assert status == 201, (status, itinerary)
    second = next(entry for entry in itinerary["items"] if entry["offer"]["id"] == other["id"])
    _, review = call("POST", f"{trip_path}/items/{second['id']}/booking-review", organizer)
    terms = {
        "item_id": second["id"],
        "offer_id": review["offer"]["id"],
        "revision": review["offer"]["revision"],
        "price": review["offer"]["price"],
    }
    responses = at_once(
        [("POST", f"{trip_path}/bookings", token, {"intent_id": str(uuid.uuid4()), **terms}) for token in (organizer, editor)]
    )
    for status, body in responses:
        print(f"     {describe(status, body)}")
    _, bookings = call("GET", f"{trip_path}/bookings", organizer)
    on_second = [booking for booking in bookings if booking["item_id"] == second["id"]]
    results.append(expect(len(on_second) == 1, f"the item has {len(on_second)} booking; the other attempt got 409"))

    print(f"\n4. Generate document clicked {PARALLEL} times at once")
    responses = at_once([("POST", f"{trip_path}/documents", (organizer, editor)[i % 2]) for i in range(PARALLEL)])
    for status, body in responses:
        print(f"     {describe(status, body)}  document {body.get('id')}  {body.get('status', '')}")
    _, documents = call("GET", f"{trip_path}/documents", organizer)
    results.append(expect(len(documents) == 1, f"the trip has {len(documents)} document"))

    print(f"\nOpen the trip in the UI to watch the booking and document finish: {trip['name']}")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
