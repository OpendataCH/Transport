"""Write the list of public GitHub projects that use the Transport API.

    GITHUB_TOKEN=... python tools/github_projects.py

GitHub's code search finds every public file that mentions transport.opendata.ch,
but it returns at most 1000 results per query. The search is therefore split by
language, the hits are folded into repositories (forks are not searched), and
GraphQL adds what the showcase shows about each one. The result goes to
transport_api/site/media/data/github-projects.json, which the "GitHub" tab of
showcase.html reads. A run takes about 15 minutes because code search allows
only ten requests a minute; once every few months is enough.

Without GITHUB_TOKEN the token of the GitHub CLI (`gh auth token`) is used.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

TARGET = (
    Path(__file__).resolve().parent.parent
    / "transport_api"
    / "site"
    / "media"
    / "data"
    / "github-projects.json"
)
QUERY = "transport.opendata.ch"
API = "https://api.github.com"

# Covers about 96 % of the hits; the rest are rare file types.
LANGUAGES = [
    "JavaScript",
    "TypeScript",
    "TSX",
    "Python",
    "PHP",
    "Java",
    "Kotlin",
    "Swift",
    "HTML",
    "JSON",
    "Markdown",
    "YAML",
    "C#",
    "Ruby",
    "Go",
    "Shell",
    "Vue",
    "Dart",
    "Objective-C",
    "Svelte",
    "CSS",
    "Text",
    "XML",
    "C++",
    "C",
    "Rust",
    "R",
    "Scala",
    "Lua",
    "Clojure",
    "CoffeeScript",
]

# GitHub shows ":house_with_garden:" as a picture; as text it is noise.
EMOJI_CODES = re.compile(r":[a-z0-9_+-]+:")

REPOSITORY_FIELDS = """
    nameWithOwner url description isFork isArchived stargazerCount
    createdAt pushedAt homepageUrl primaryLanguage { name } owner { __typename }
"""


def main() -> int:
    token = (
        os.environ.get("GITHUB_TOKEN")
        or subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, check=True
        ).stdout.strip()
    )

    names, hits = set(), 0
    for language in LANGUAGES:
        found, total = search(token, f"{QUERY} language:{language}")
        names |= found
        hits += total
        print(f"{language}: {total} files, {len(names)} repositories so far", file=sys.stderr)

    repositories = [r for r in describe(token, sorted(names)) if not r["isFork"]]
    write(repositories, hits)
    print(f"{len(repositories)} repositories -> {TARGET}")
    return 0


def search(token: str, query: str) -> tuple[set[str], int]:
    """Repository names of all files a code search returns (at most 1000)."""
    names, total, page = set(), 0, 1
    while True:
        result = request(
            token,
            f"{API}/search/code?"
            + urllib.parse.urlencode({"q": query, "per_page": 100, "page": page}),
        )
        total = result["total_count"]
        names |= {item["repository"]["full_name"] for item in result["items"]}
        if page * 100 >= min(total, 1000) or not result["items"]:
            return names, total
        page += 1
        time.sleep(7)  # code search: 10 requests a minute


def describe(token: str, names: list[str]) -> list[dict]:
    """GraphQL details for each repository, fifty per request."""
    out = []
    for start in range(0, len(names), 50):
        chunk = names[start : start + 50]
        fields = "".join(
            f"r{i}: repository(owner: {json.dumps(n.split('/')[0])}, "
            f"name: {json.dumps(n.split('/')[1])}) {{ {REPOSITORY_FIELDS} }}"
            for i, n in enumerate(chunk)
        )
        data = request(token, f"{API}/graphql", {"query": f"query {{ {fields} }}"})
        out += [r for r in (data.get("data") or {}).values() if r]
    return out


def request(token: str, url: str, body: dict | None = None) -> dict:
    for attempt in range(5):
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code not in (403, 429, 502, 503) or attempt == 4:
                raise
            time.sleep(60)  # rate limit or a hiccup: wait a minute and try again
    raise AssertionError("unreachable")


def write(repositories: list[dict], hits: int) -> None:
    """The compact list the showcase reads, most-starred first."""
    rows = sorted(
        (
            {
                "name": r["nameWithOwner"],
                "url": r["url"],
                "description": EMOJI_CODES.sub("", r["description"] or "").strip(),
                "language": (r["primaryLanguage"] or {}).get("name", ""),
                "stars": r["stargazerCount"],
                "created": r["createdAt"][:10],
                "pushed": (r["pushedAt"] or r["createdAt"])[:10],
                "organisation": r["owner"]["__typename"] == "Organization",
                "archived": r["isArchived"],
                "homepage": r["homepageUrl"] or "",
            }
            for r in repositories
        ),
        key=lambda r: (-r["stars"], r["name"].lower()),
    )
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    TARGET.write_text(
        json.dumps(
            {
                "generated": date.today().isoformat(),
                "query": QUERY,
                "files": hits,
                "repositories": rows,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    sys.exit(main())
