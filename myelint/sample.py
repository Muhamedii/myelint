"""A small made-up project with two months of history, used by `myelint demo` and the tests."""
import os
import random
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PEOPLE = [("Sam Carter", "sam@example.com"), ("Priya Nair", "priya@example.com"),
          ("Tom Becker", "tom@example.com"), ("Aiko Mori", "aiko@example.com")]
OWNER = PEOPLE[0]
# (days ago, author index, ticket, files, subject, body)
STORY = [
    (58, 1, "LOAN-101", ["src/Loans/Kiosk.ts"], "Add kiosk client", ""),
    (57, 1, "LOAN-101", ["src/Loans/Kiosk.ts", "tests/Loans/KioskTests.ts"], "Kiosk retries on timeout",
     "Note: the kiosk test server drops about 1 in 20 calls, so every kiosk call retries three times."),
    (55, 0, "LIB-40", ["src/Catalog/Search.ts"], "Catalog search service", ""),
    (54, 2, "LIB-41", ["src/Members/Signup.ts", "src/Api/MembersController.ts"], "Member sign-up flow", ""),
    (52, 0, "LIB-40", ["src/Catalog/Search.ts", "src/Catalog/Cache.ts"], "Cache search results in memory",
     "Decision: cache search results in memory for now because Redis is not provisioned in staging yet."),
    (50, 3, "LOAN-103", ["src/Loans/Ledger.ts"], "Loan ledger for checkouts and returns", ""),
    (48, 1, "LOAN-104", ["src/Loans/Ledger.ts", "src/Loans/Fees.ts"], "Fix rounding in late fee split",
     "Risk: late fees are rounded per item, so totals can be off by one cent on large returns."),
    (47, 3, "LOAN-104", ["src/Loans/Fees.ts", "tests/Loans/FeesTests.ts"], "Rounding tests for splits", ""),
    (45, 2, "LIB-44", ["src/Members/Card.ts"], "Library card photo upload", ""),
    (44, 2, "LIB-44", ["src/Members/Card.ts", "src/Api/MembersController.ts"], "Card status endpoint",
     "Question: do we block loans for members whose card expired, or only warn?"),
    (43, 0, "LIB-47", ["src/Catalog/Cache.ts"], "Fix stale search results after a title is renamed", ""),
    (41, 0, "LIB-46", ["src/Catalog/Reports.ts", "src/Api/ReportsController.ts"], "Monthly report export", ""),
    (40, 1, "LOAN-108", ["src/Loans/Kiosk.ts"], "Idempotency keys on kiosk calls",
     "Decision: every checkout request carries an idempotency key, after the duplicate loan on staging."),
    (39, 0, "LIB-47", ["src/Catalog/Cache.ts"], "Fix cache serving removed titles", ""),
    (38, 3, "LOAN-109", ["src/Loans/Webhooks.ts", "src/Api/WebhooksController.ts"], "Kiosk webhooks receiver", ""),
    (36, 0, "LIB-48", ["src/Catalog/Cache.ts", "src/Catalog/Search.ts"], "Invalidate cache on new title", ""),
    (35, 2, "LIB-49", ["src/Members/Signup.ts"], "Sign-up: proof of address check", ""),
    (34, 0, "LIB-50", ["src/Catalog/Cache.ts", "src/Catalog/Search.ts"], "Fix stale results after bulk import", ""),
    (33, 1, "LOAN-112", ["src/Loans/Ledger.ts", "src/Loans/Kiosk.ts"], "Reconcile ledger with shelf scan",
     "Risk: reconciliation runs nightly only; a failed return is not noticed until the next morning."),
    (31, 3, "LOAN-112", ["src/Loans/Reconcile.ts", "tests/Loans/ReconcileTests.ts"], "Reconciliation job", ""),
    (30, 0, "LIB-51", ["src/Catalog/Cache.ts"], "Hotfix: search cache not cleared on restart", ""),
    (29, 0, "LIB-52", ["src/Catalog/Reports.ts"], "Reports: loans per branch", ""),
    (27, 2, "LIB-53", ["src/Members/Notifications.ts"], "Email members on due date", ""),
    (26, 1, "LOAN-115", ["src/Loans/Kiosk.ts", "src/Loans/Webhooks.ts"], "Handle kiosk test server outage",
     "Note: loan changes need a security review from Tom before merge, otherwise the release is blocked."),
    (25, 0, "LIB-54", ["src/Catalog/Cache.ts"], "Fix stale availability in search results", ""),
    (24, 2, "LOAN-115", ["src/Loans/Kiosk.ts"], "Security review fixes for kiosk client", ""),
    (22, 0, "LIB-55", ["src/Catalog/Cache.ts", "src/Api/ReportsController.ts"], "Move search cache to Redis",
     "Decision: move the search cache to Redis now that staging has it; in-memory cache caused stale results."),
    (20, 3, "LOAN-118", ["src/Loans/Ledger.ts"], "Ledger: partial returns", ""),
    (18, 1, "LOAN-119", ["src/Loans/Fees.ts", "src/Loans/Ledger.ts"], "Carry rounding remainder to last item",
     "Decision: the rounding remainder goes to the last item in the split so totals always match."),
    (16, 2, "LIB-58", ["src/Members/Card.ts", "src/Members/Notifications.ts"], "Warn members before card expiry", ""),
    (14, 0, "LIB-59", ["src/Catalog/Search.ts", "src/Catalog/Reports.ts"], "Search history chart data", ""),
    (12, 1, "LOAN-121", ["src/Loans/Kiosk.ts", "tests/Loans/KioskTests.ts"], "Return batching", ""),
    (10, 3, "LOAN-121", ["src/Loans/Reconcile.ts"], "Reconcile batched returns",
     "Question: should a failed item fail the whole return batch or only itself?"),
    (8, 2, "LIB-61", ["src/Api/MembersController.ts", "src/Members/Signup.ts"], "Sign-up API pagination", ""),
    (6, 0, "LIB-62", ["src/Catalog/Cache.ts"], "Redis cache key per language", ""),
    (5, 1, "LOAN-124", ["src/Loans/Webhooks.ts"], "Verify webhook signatures",
     "Risk: webhook signature secret is shared between staging and production."),
    (3, 3, "LOAN-125", ["src/Loans/Ledger.ts", "src/Loans/Reconcile.ts"], "Hourly reconciliation",
     "Decision: reconcile hourly instead of nightly so failed returns are caught the same day."),
    (2, 0, "LIB-64", ["src/Catalog/Reports.ts", "src/Api/ReportsController.ts"], "Export report as PDF", ""),
    (1, 2, "LIB-65", ["src/Members/Card.ts"], "Block loans on expired card",
     "Decision: loans are blocked when the card is expired; a warning was not enough for the library board."),
    (0, 1, "LOAN-127", ["src/Loans/Kiosk.ts", "src/Loans/Fees.ts"], "Return batch size limit",
     "Question: what batch size does the kiosk accept in production? The test server allows 500."),
    (0, 0, "LIB-66", ["src/Catalog/Search.ts"], "Search per language",
     "Note: titles are stored in English and translated on read."),
]


def run(repo, *args, env=None):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def commit(repo, who, days_ago, ticket, files, subject, body="", content=None, minutes=None):
    """Add one commit to the sample repo, dated days_ago in the past."""
    rnd = random.Random(f"{ticket}{subject}")
    for f in files:
        p = Path(repo) / f
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a") as fh:
            fh.write((content or f"// {ticket} {subject} {rnd.random()}") + "\n")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    when = (now - timedelta(days=days_ago, minutes=minutes if minutes is not None else rnd.randint(5, 300))).isoformat()
    name, email = PEOPLE[who]
    env = {**os.environ, "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": when,
           "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email, "GIT_COMMITTER_DATE": when}
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", f"{ticket} {subject}" + (f"\n\n{body}" if body else ""), env=env)


def main(dest):
    repo = Path(dest) / "city-library"
    if (repo / ".git").exists():
        return repo  # already built
    repo.mkdir(parents=True, exist_ok=True)
    run(repo, "init", "-q", "-b", "main")
    run(repo, "config", "user.name", OWNER[0])
    run(repo, "config", "user.email", OWNER[1])
    run(repo, "config", "commit.gpgsign", "false")
    for days, who, ticket, files, subject, body in STORY:
        commit(repo, who, days, ticket, files, subject, body)
    return repo


if __name__ == "__main__":
    print(main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/myelint-sample"))
