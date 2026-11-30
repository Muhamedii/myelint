"""Azure DevOps: pull requests on your repos and the work items assigned to you."""
import base64
import re
import urllib.parse

from .. import config
from . import clip, http

NAME = "azure_devops"
V = "api-version=7.1"


def collect(cfg, store, since):
    pat = config.secret("azure_devops")
    if not pat:
        raise RuntimeError("needs a personal access token (myelint connect azure_devops)")
    headers = {"Authorization": "Basic " + base64.b64encode(f":{pat}".encode()).decode()}
    quote = urllib.parse.quote
    base = cfg["senses"]["azure_devops"].get("base_url", "https://dev.azure.com").rstrip("/")
    seen_projects = set()
    for proj in cfg["projects"]:
        az = proj.get("azure")
        if not az:
            continue
        root = f"{base}/{quote(az['org'])}/{quote(az['project'])}"
        skip = 0
        while skip < 2000:
            res = http(f"{root}/_apis/git/repositories/{quote(az['repo'])}/pullrequests"
                       f"?searchCriteria.status=all&$top=100&$skip={skip}&{V}", headers)
            prs = (res or {}).get("value") or []
            old = False
            for pr in prs:
                when = pr.get("closedDate") or pr["creationDate"]
                if when < since:
                    old = True
                    continue
                state = {"completed": "merged", "abandoned": "closed", "active": "open"}.get(pr["status"], pr["status"])
                num = pr["pullRequestId"]
                text = f"{pr.get('title', '')}\n{pr.get('description', '')}"
                yield {
                    "uid": f"azure:{az['org']}/{az['repo']}:pr:{num}:{state}", "source": "azure_devops",
                    "kind": "pr", "ts": when, "project": proj["name"],
                    "actor": pr["createdBy"]["displayName"],
                    "actor_email": pr["createdBy"].get("uniqueName", ""),
                    "title": clip(f"PR {num} {state}: {pr.get('title', '')}", 300),
                    "body": clip(pr.get("description") or "", 1500),
                    "url": f"{root}/_git/{quote(az['repo'])}/pullrequest/{num}",
                    "refs": {"repo": proj["name"], "pr": num, "state": state,
                             "tickets": sorted({f"#{n}" for n in re.findall(r"(?<![\w&])(?:AB)?#(\d{1,7})\b", text)}),
                             "reviewers": sorted({r["displayName"] for r in pr.get("reviewers") or []
                                                  if not r.get("isContainer")}),
                             "branch": pr.get("sourceRefName", "").replace("refs/heads/", "")},
                }
            if old or len(prs) < 100:
                break
            skip += 100

        if (az["org"], az["project"]) in seen_projects:
            continue
        seen_projects.add((az["org"], az["project"]))
        wiql = {"query": "Select [System.Id] From WorkItems Where [System.AssignedTo] = @Me "
                         f"And [System.ChangedDate] >= '{since[:10]}' Order By [System.ChangedDate] Desc"}
        ids = [w["id"] for w in (http(f"{root}/_apis/wit/wiql?$top=400&{V}", headers, wiql) or {}).get("workItems", [])]
        fields = "System.Title,System.State,System.WorkItemType,System.AssignedTo,System.CreatedBy,System.ChangedDate,System.Description"
        for i in range(0, len(ids), 200):
            chunk = ",".join(str(x) for x in ids[i:i + 200])
            res = http(f"{base}/{quote(az['org'])}/_apis/wit/workitems?ids={chunk}&fields={fields}&{V}", headers)
            for wi in (res or {}).get("value") or []:
                f = wi["fields"]
                owner = (f.get("System.AssignedTo") or {}).get("displayName", "")
                desc = re.sub(r"<[^>]+>", " ", f.get("System.Description") or "")
                yield {
                    "uid": f"azure:{az['org']}:wi:{wi['id']}:{f.get('System.ChangedDate', '')[:19]}",
                    "source": "azure_devops", "kind": "ticket", "ts": f.get("System.ChangedDate"),
                    "project": proj["name"], "actor": owner,
                    "title": clip(f"#{wi['id']} [{f.get('System.State', '')}] {f.get('System.Title', '')}", 300),
                    "body": clip(desc, 1500), "url": f"{root}/_workitems/edit/{wi['id']}",
                    "refs": {"tickets": [f"#{wi['id']}"], "status": f.get("System.State", ""),
                             "assignee": owner,
                             "reporter": (f.get("System.CreatedBy") or {}).get("displayName", ""),
                             "type": f.get("System.WorkItemType", "")},
                }
