"""Example sense: merge requests from GitLab. Copy to ~/.myelint/senses/gitlab.py to use it.

A sense is one module with a NAME and a collect() that yields signals. That is the whole contract.
This one is an untested starting point, not a supported integration.

    export GITLAB_TOKEN=...            # a read_api token
    export GITLAB_PROJECT=group/repo   # the project path on gitlab.com
"""
import json
import os
import urllib.parse
import urllib.request

NAME = "gitlab"


def collect(cfg, store, since):
    """Yield one signal per merge request updated since `since` (an ISO time in UTC)."""
    token, project = os.environ.get("GITLAB_TOKEN"), os.environ.get("GITLAB_PROJECT")
    if not token or not project:
        raise RuntimeError("set GITLAB_TOKEN and GITLAB_PROJECT")
    base = os.environ.get("GITLAB_URL", "https://gitlab.com").rstrip("/")
    url = (f"{base}/api/v4/projects/{urllib.parse.quote(project, safe='')}/merge_requests"
           f"?updated_after={since}&per_page=100&order_by=updated_at")
    req = urllib.request.Request(url, headers={"PRIVATE-TOKEN": token})
    with urllib.request.urlopen(req, timeout=30) as r:
        items = json.loads(r.read())
    name = cfg["projects"][0]["name"] if cfg["projects"] else None
    for mr in items:
        yield {
            "uid": f"gitlab:mr:{mr['id']}:{mr['updated_at']}",   # unique: the same event is never stored twice
            "source": NAME,
            "kind": "pr",                                         # commit | merge | pr | ticket | note
            "ts": mr["updated_at"][:19] + "Z",
            "project": name,
            "actor": (mr.get("author") or {}).get("name", ""),
            "title": mr["title"],
            "body": mr.get("description") or "",
            "url": mr["web_url"],
            "refs": {"pr": mr["iid"], "state": mr["state"]},
        }
