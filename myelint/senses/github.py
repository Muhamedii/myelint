"""GitHub pull requests with their reviews and review comments."""
from .. import config
from . import clip, http
from .git import find_tickets

NAME = "github"


def collect(cfg, store, since):
    token = config.secret("github")
    headers = {"X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    budget = cfg["senses"]["github"].get("reviews_for", 150)
    API = cfg["senses"]["github"].get("api", "https://api.github.com").rstrip("/")  # GitHub Enterprise: set this
    for proj in cfg["projects"]:
        slug = proj.get("github")
        if not slug:
            continue
        keys = set(proj.get("ticket_keys") or [])
        page = 1
        while page <= 20:
            prs = http(f"{API}/repos/{slug}/pulls?state=all&sort=updated&direction=desc&per_page=100&page={page}",
                       headers)
            if not prs:
                break
            stop = False
            for pr in prs:
                if pr["updated_at"] < since:
                    stop = True
                    break
                state = "merged" if pr.get("merged_at") else pr["state"]
                when = pr.get("merged_at") or pr.get("closed_at") or pr["created_at"]
                num = pr["number"]
                reviewers = {u["login"] for u in pr.get("requested_reviewers") or []}
                notes = []
                if budget > 0:
                    budget -= 1
                    for rv in http(f"{API}/repos/{slug}/pulls/{num}/reviews?per_page=50", headers) or []:
                        if rv.get("user") and rv["user"]["login"] != pr["user"]["login"]:
                            reviewers.add(rv["user"]["login"])
                            if rv.get("body"):
                                notes.append(f"{rv['user']['login']} ({rv['state'].lower()}): {clip(rv['body'], 240)}")
                    for c in http(f"{API}/repos/{slug}/pulls/{num}/comments?per_page=30", headers) or []:
                        if c.get("user"):
                            notes.append(f"{c['user']['login']} on {c.get('path', '')}: {clip(c['body'], 240)}")
                body = clip(pr.get("body") or "", 1500)
                if notes:
                    body += "\nReview notes:\n" + "\n".join(notes[:12])
                text = f"{pr['title']}\n{pr.get('body') or ''}\n{pr['head']['ref']}"
                yield {
                    "uid": f"github:{slug}:pr:{num}:{state}", "source": "github", "kind": "pr",
                    "ts": when, "project": proj["name"], "actor": pr["user"]["login"],
                    "title": clip(f"PR #{num} {state}: {pr['title']}", 300), "body": body,
                    "url": pr["html_url"],
                    "refs": {"repo": proj["name"], "pr": num, "state": state,
                             "tickets": find_tickets(text, keys), "reviewers": sorted(reviewers),
                             "branch": pr["head"]["ref"]},
                }
            if stop or len(prs) < 100:
                break
            page += 1
