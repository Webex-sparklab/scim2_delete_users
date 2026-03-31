"""
scim2_delete_users.py

Bulk delete Webex users via Identity SCIM v2.

Input (choose one):
    - --csv <input.csv> [--email-column Email]
    - --failed-only-from <prior_results.csv>  (retries: error, not_found_on_delete)

Safety:
    - Use --dry-run to resolve IDs without deleting.
    - Delete mode requires --confirm-delete.

Quick start:
    Dry-run:
        python3 scim2_delete_users.py --token "TOKEN" --org-id "ORG" --csv users.csv --dry-run --out resolve_results.csv

    Delete:
        python3 scim2_delete_users.py --token "TOKEN" --org-id "ORG" --csv users.csv --confirm-delete --out delete_results.csv

Output statuses:
    - resolved, deleted, not_found, not_found_on_delete, error

Notes:
    - Uses SCIM lookup filter: userName eq "{email}" for tenant compatibility.
    - Prints run summary: elapsed, rows/sec, retry_count, and status counts.

"""

import csv
import sys
import time
import random
import argparse
import threading
from collections import Counter
from typing import Optional, Dict, Any, List, Tuple
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed

IDENTITY_SCIM_BASE = "https://webexapis.com/identity/scim"

class WebexIdentitySCIMClient:
    def __init__(self, token: str, org_id: str, timeout: int = 30, max_retries: int = 10):
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/scim+json",
            "Content-Type": "application/scim+json",
        })
        self.org_id = org_id
        self.timeout = timeout
        self.max_retries = max_retries
        self._retry_lock = threading.Lock()
        self.retry_count = 0

    def _request_with_retries(self, method: str, url: str, **kwargs) -> requests.Response:
        for attempt in range(1, self.max_retries + 1):
            resp = self.session.request(method, url, timeout=self.timeout, **kwargs)

            if resp.status_code < 400:
                return resp

            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt == self.max_retries:
                    return resp

                retry_after = resp.headers.get("Retry-After")
                if retry_after:
                    sleep_s = float(retry_after)
                else:
                    sleep_s = min(60.0, 2 ** (attempt - 1)) + random.random()

                with self._retry_lock:
                    self.retry_count += 1

                time.sleep(sleep_s)
                continue

            return resp

        return resp

    def _users_url(self) -> str:
        return f"{IDENTITY_SCIM_BASE}/{self.org_id}/v2/Users"

    def lookup_user_id_by_email(self, email: str) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        This Webex Identity SCIM tenant rejects emails.value filtering (invalidFilter).
        Use userName only.
        """
        url = self._users_url()
        flt = f'userName eq "{email}"'
        params = {"filter": flt, "startIndex": 1, "count": 1}
        resp = self._request_with_retries("GET", url, params=params)

        dbg: Dict[str, Any] = {"filter": flt, "http_status": resp.status_code}

        if resp.status_code in (401, 403):
            dbg["detail"] = resp.text[:500]
            raise RuntimeError(f"Auth/permission error on lookup ({resp.status_code}): {dbg['detail']}")

        if resp.status_code >= 400:
            dbg["detail"] = resp.text[:800]
            raise RuntimeError(f"Lookup failed ({resp.status_code}) for {email} filter={flt}: {dbg['detail']}")

        data = resp.json()
        resources = data.get("Resources", []) or []
        dbg["totalResults"] = data.get("totalResults")

        if not resources:
            dbg["detail"] = "No match"
            return None, dbg

        return resources[0].get("id"), dbg

    def delete_user(self, user_id: str) -> int:
        url = f"{self._users_url()}/{user_id}"
        resp = self._request_with_retries("DELETE", url, json={})

        if resp.status_code in (200, 202, 204):
            return resp.status_code
        if resp.status_code == 404:
            return 404

        raise RuntimeError(f"Delete failed ({resp.status_code}) for id={user_id}: {resp.text[:500]}")

def read_emails_from_csv(path: str, column: str) -> List[str]:
    emails: List[str] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or column not in reader.fieldnames:
            raise ValueError(f"CSV missing column '{column}'. Found columns: {reader.fieldnames}")
        for row in reader:
            email = (row.get(column) or "").strip()
            if email:
                emails.append(email)
    return emails

def read_failed_emails_from_results(path: str) -> List[str]:
    statuses_to_retry = {"error", "not_found_on_delete"}
    emails: List[str] = []

    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        required = {"email", "status"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"Results CSV must include columns {sorted(required)}. Found columns: {reader.fieldnames}"
            )

        for row in reader:
            status = (row.get("status") or "").strip()
            email = (row.get("email") or "").strip()
            if email and status in statuses_to_retry:
                emails.append(email)

    return emails

def worker(client: WebexIdentitySCIMClient, email: str, dry_run: bool) -> Dict[str, Any]:
    try:
        user_id, dbg = client.lookup_user_id_by_email(email)
        if not user_id:
            return {
                "email": email,
                "status": "not_found",
                "user_id": None,
                "http_status": dbg.get("http_status"),
                "filter": dbg.get("filter"),
                "totalResults": dbg.get("totalResults"),
                "detail": dbg.get("detail"),
            }

        if dry_run:
            return {"email": email, "status": "resolved", "user_id": user_id, "filter": dbg.get("filter")}

        code = client.delete_user(user_id)
        if code == 404:
            return {"email": email, "status": "not_found_on_delete", "user_id": user_id, "http_status": 404}

        return {"email": email, "status": "deleted", "user_id": user_id, "http_status": code}

    except Exception as e:
        return {"email": email, "status": "error", "error": str(e)}

def main():
    parser = argparse.ArgumentParser(description="Delete Webex users via Identity SCIM v2 using emails from a CSV.")
    parser.add_argument("--token", required=True, help="Webex access token with admin rights for the org")
    parser.add_argument("--org-id", required=True, help="Webex orgId for identity/scim/{orgId}/v2")
    parser.add_argument("--csv", help="Path to input CSV")
    parser.add_argument("--email-column", default="Email", help="CSV column containing emails (default: Email)")
    parser.add_argument(
        "--failed-only-from",
        help="Path to prior results CSV; retries only rows with status=error or status=not_found_on_delete",
    )
    parser.add_argument("--workers", type=int, default=10, help="Concurrent workers (default: 10)")
    parser.add_argument("--out", default="results.csv", help="Output results CSV (default: results.csv)")
    parser.add_argument("--dry-run", action="store_true", help="Resolve userIds only; do not delete")
    parser.add_argument(
        "--confirm-delete",
        action="store_true",
        help="Required safety flag for destructive runs (must be set when --dry-run is not used)",
    )
    args = parser.parse_args()

    if not args.csv and not args.failed_only_from:
        parser.error("Provide either --csv or --failed-only-from")

    if not args.dry_run and not args.confirm_delete:
        parser.error("Destructive run blocked: add --confirm-delete or use --dry-run")

    if args.csv and args.failed_only_from:
        parser.error("Use only one input source: --csv or --failed-only-from")

    start_ts = time.perf_counter()

    client = WebexIdentitySCIMClient(token=args.token, org_id=args.org_id)

    if args.failed_only_from:
        emails = read_failed_emails_from_results(args.failed_only_from)
        source_desc = f"failed-only input from {args.failed_only_from}"
    else:
        emails = read_emails_from_csv(args.csv, args.email_column)
        source_desc = f"CSV input {args.csv}"

    if not emails:
        print("No emails found.")
        sys.exit(1)

    # de-dupe preserve order (case-insensitive)
    seen = set()
    uniq = []
    for e in emails:
        el = e.lower()
        if el not in seen:
            seen.add(el)
            uniq.append(e)
    emails = uniq

    print(f"Loaded {len(emails)} unique emails from {source_desc}. Starting {'dry-run' if args.dry_run else 'delete'} with {args.workers} workers...")

    results: List[Optional[Dict[str, Any]]] = [None] * len(emails)
    status_counts: Counter = Counter()

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(worker, client, email, args.dry_run): idx for idx, email in enumerate(emails)}
        for i, fut in enumerate(as_completed(futures), start=1):
            idx = futures[fut]
            r = fut.result()
            results[idx] = r

            st = r.get("status")
            status_counts[st if st else "unknown"] += 1

            if i % 500 == 0 or i == len(emails):
                print(
                    "Progress: "
                    f"{i}/{len(emails)} | "
                    f"resolved={status_counts.get('resolved', 0)} "
                    f"deleted={status_counts.get('deleted', 0)} "
                    f"not_found={status_counts.get('not_found', 0)} "
                    f"not_found_on_delete={status_counts.get('not_found_on_delete', 0)} "
                    f"errors={status_counts.get('error', 0)}"
                )

    fieldnames = ["email", "status", "user_id", "http_status", "filter", "totalResults", "detail", "error"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for r in results:
            if r is None:
                continue
            w.writerow({k: r.get(k) for k in fieldnames})

    elapsed_s = time.perf_counter() - start_ts
    total = len(emails)
    rows_per_sec = (total / elapsed_s) if elapsed_s > 0 else 0.0

    print(
        "Done. "
        f"resolved={status_counts.get('resolved', 0)}, "
        f"deleted={status_counts.get('deleted', 0)}, "
        f"not_found={status_counts.get('not_found', 0)}, "
        f"not_found_on_delete={status_counts.get('not_found_on_delete', 0)}, "
        f"errors={status_counts.get('error', 0)}"
    )
    print(
        "Summary: "
        f"elapsed={elapsed_s:.2f}s, "
        f"rows_per_sec={rows_per_sec:.2f}, "
        f"retry_count={client.retry_count}, "
        f"input_rows={total}"
    )
    print(f"Results saved: {args.out}")

if __name__ == "__main__":
    main()