"""Small JSON files in state/ that the nightly job commits back to the repo."""
import base64
import json
import os

import requests

DIR = "state"


def load(name, default=None):
    try:
        with open(f"{DIR}/{name}.json") as f:
            return json.load(f)
    except FileNotFoundError:
        return {} if default is None else default


def save(name, obj):
    os.makedirs(DIR, exist_ok=True)
    with open(f"{DIR}/{name}.json", "w") as f:
        json.dump(obj, f, indent=2, sort_keys=True, default=str)


def autopilot():
    """Live read of state/autopilot.txt from GitHub (falls back to local copy)."""
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    text = None
    if repo and token:
        try:
            r = requests.get(f"https://api.github.com/repos/{repo}/contents/{DIR}/autopilot.txt",
                             headers={"Authorization": f"Bearer {token}"}, timeout=10)
            if r.ok:
                text = base64.b64decode(r.json()["content"]).decode()
        except requests.RequestException:
            pass
    if text is None:
        try:
            text = open(f"{DIR}/autopilot.txt").read()
        except FileNotFoundError:
            text = "on"
    return text.strip().lower() != "off"
