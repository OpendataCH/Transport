"""Daily counts of the API, from the access log into the association's Umami.

The API is called by programs, not browsers, so Umami's tracker never sees it,
and at several million requests a day one Umami event per request is out of the
question. Instead, per finished day and endpoint, one event in the Umami
website «Transport API» (fixed id below, created by the portal's deploy.sh):

    event name   api:connections, api:stationboard, api:locations, ...
    event data   count          requests that day
                 client_errors  answers 4xx (429 included)
                 server_errors  answers 5xx
                 clients        distinct caller addresses (counted, not kept)
                 avg_ms         mean response time in milliseconds

Reads the daily files access_log_receiver.py writes (access-YYYY-MM-DD.log.gz)
and prints SQL for psql on the umami database; ids are derived from day and
endpoint, so a day written twice stays written once. Run on OPEN-PRD by
prod/transport-umami-stats.timer:

    python3 api_stats_to_umami.py /logs [--days N] | docker exec -i portal-db-1 psql -U portal -d umami

Without --days: yesterday. With --days N: the last N finished days (the log
keeps 30). Standard library only.
"""

import argparse
import gzip
import os
import re
import uuid
from collections import defaultdict
from datetime import date, timedelta

WEBSITE = "7c1e0a40-5b6d-4f2e-9a01-1d3e5f7a9b09"
HOST = "transport.opendata.ch"
NS = uuid.UUID("3b7e2f90-61c4-4d8a-9e15-c0a7d2f4b8e3")
ENDPOINTS = {"connections", "stationboard", "locations", "trip", "formation", "fare", "journey"}

# Combined format plus request time and upstream time, as transport.conf logs it.
LINE = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "(?:[A-Z]+) (\S+)[^"]*" (\d{3}) \S+ "[^"]*" "[^"]*"(?: (\S+))?')


def endpoint(path: str) -> str | None:
    path = path.split("?", 1)[0]
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2 and parts[0] in ("v1", "v2"):
        name = parts[1]
        return f"api:{name}" if name in ENDPOINTS else f"api:{parts[0]}-other"
    if parts and parts[0] == "mcp":
        return "api:mcp"
    return None  # the website itself; its pages are counted by the tracker


def count(path: str) -> dict:
    stats = defaultdict(lambda: {"count": 0, "client_errors": 0, "server_errors": 0, "ms": 0.0, "timed": 0, "ips": set()})
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", errors="replace") as lines:
        for line in lines:
            m = LINE.match(line)
            if not m:
                continue
            ip, target, status, rt = m.groups()
            name = endpoint(target)
            if not name:
                continue
            s = stats[name]
            s["count"] += 1
            if status[0] == "4":
                s["client_errors"] += 1
            elif status[0] == "5":
                s["server_errors"] += 1
            if rt and rt != "-":
                try:
                    s["ms"] += float(rt) * 1000
                    s["timed"] += 1
                except ValueError:
                    pass
            s["ips"].add(ip)
    return stats


def q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def sql(day: str, stats: dict) -> list[str]:
    # Noon local time, so the day stays the day in every time zone Umami shows.
    at = f"{day} 12:00:00+01"
    session = uuid.uuid5(NS, f"session|{day}")
    out = [
        "INSERT INTO session (session_id, website_id, created_at) VALUES "
        f"({q(str(session))}, {q(WEBSITE)}, {q(at)}) ON CONFLICT DO NOTHING;"
    ]
    for name, s in sorted(stats.items()):
        event = uuid.uuid5(NS, f"event|{day}|{name}")
        out.append(
            "INSERT INTO website_event (event_id, website_id, session_id, visit_id, created_at, url_path, "
            "hostname, event_type, event_name) VALUES "
            f"({q(str(event))}, {q(WEBSITE)}, {q(str(session))}, {q(str(session))}, {q(at)}, "
            f"{q('/' + name.split(':', 1)[1])}, {q(HOST)}, 2, {q(name)}) ON CONFLICT DO NOTHING;"
        )
        values = {
            "count": s["count"],
            "client_errors": s["client_errors"],
            "server_errors": s["server_errors"],
            "clients": len(s["ips"]),
            "avg_ms": round(s["ms"] / s["timed"]) if s["timed"] else 0,
        }
        for key, value in values.items():
            row = uuid.uuid5(NS, f"data|{day}|{name}|{key}")
            # data_type 2 = number in Umami's event_data.
            out.append(
                "INSERT INTO event_data (event_data_id, website_id, website_event_id, data_key, number_value, "
                "data_type, created_at) VALUES "
                f"({q(str(row))}, {q(WEBSITE)}, {q(str(event))}, {q(key)}, {value}, 2, {q(at)}) "
                "ON CONFLICT DO NOTHING;"
            )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("log_dir")
    parser.add_argument("--days", type=int, default=1)
    args = parser.parse_args()
    print("BEGIN;")
    for back in range(args.days, 0, -1):
        day = (date.today() - timedelta(days=back)).isoformat()
        for name in (f"access-{day}.log.gz", f"access-{day}.log"):
            path = os.path.join(args.log_dir, name)
            if os.path.exists(path):
                print("\n".join(sql(day, count(path))))
                break
    print("COMMIT;")


if __name__ == "__main__":
    main()
