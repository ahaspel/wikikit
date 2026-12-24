"""Print the public key that can search one index and nothing else, making it if
there is none.  Runs ON the search server (wikikit.site.publish sends it), whose
Python is old: standard library only."""
import json
import os
import urllib.request

URL = os.environ.get("MEILI_URL", "http://localhost:7700")
INDEX = os.environ["MEILI_INDEX"]


def call(method, path, data=None):
    request = urllib.request.Request(
        URL + path, method=method, data=json.dumps(data).encode() if data else None,
        headers={"Authorization": "Bearer " + os.environ["MEILI_MASTER_KEY"],
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.load(answer)


keys = [k for k in call("GET", "/keys?limit=1000")["results"]
        if k["actions"] == ["search"] and k["indexes"] == [INDEX]]
key = keys[0] if keys else call("POST", "/keys", {
    "name": INDEX + " site", "description": "Public: the site's search box",
    "actions": ["search"], "indexes": [INDEX], "expiresAt": None})
print("search key (public) for " + INDEX + ": " + key["key"])
