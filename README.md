# scim2_delete_users.py

Operator guide for `scim2_delete_users.py`, a bulk Webex user deletion script using Identity SCIM v2.

## Quick command cheatsheet

```bash
# Install deps
python3 -m pip install -r requirements.txt

# Dry-run
python3 scim2_delete_users.py --token "TOKEN" --org-id "ORG_ID" --csv users.csv --dry-run --out resolve_results.csv

# Delete (requires confirmation flag)
python3 scim2_delete_users.py --token "TOKEN" --org-id "ORG_ID" --csv users.csv --confirm-delete --out delete_results.csv

# Retry previous failures only
python3 scim2_delete_users.py --token "TOKEN" --org-id "ORG_ID" --failed-only-from delete_results.csv --confirm-delete --out retry_results.csv
```

## What this script does

For each input email, the script:
1. Looks up a SCIM user by `userName`.
2. In `--dry-run`, reports `resolved` and does not delete.
3. In delete mode, requires `--confirm-delete`, then performs SCIM DELETE.
4. Writes an output CSV for audit and retry workflows.

SCIM endpoints used:
- Lookup: `GET /identity/scim/{orgId}/v2/Users?filter=userName eq "{email}"`
- Delete: `DELETE /identity/scim/{orgId}/v2/Users/{userId}`

## Requirements

- Python 3.8+
- `requests`
- Webex admin token with SCIM permissions
- Webex `orgId` (required input; not auto-resolved by script)

Install:

```bash
python3 -m pip install -r requirements.txt
```

## Input sources

Use exactly one of these:
- `--csv <input.csv>` (default email column: `Email`, configurable via `--email-column`)
- `--failed-only-from <results.csv>` (retries only `error` and `not_found_on_delete`)

Example CSV header:

```csv
Display name,Admin roles,Status,Email
```

## Usage

### Dry-run (recommended first)

```bash
python3 scim2_delete_users.py \
  --token "YOUR_TOKEN" \
  --org-id "YOUR_ORG_ID" \
  --csv "users.csv" \
  --email-column Email \
  --workers 10 \
  --dry-run \
  --out resolve_results.csv
```

### Delete (requires safety flag)

```bash
python3 scim2_delete_users.py \
  --token "YOUR_TOKEN" \
  --org-id "YOUR_ORG_ID" \
  --csv "users.csv" \
  --email-column Email \
  --workers 5 \
  --confirm-delete \
  --out delete_results.csv
```

### Retry prior failures only

```bash
python3 scim2_delete_users.py \
  --token "YOUR_TOKEN" \
  --org-id "YOUR_ORG_ID" \
  --failed-only-from delete_results.csv \
  --workers 5 \
  --confirm-delete \
  --out retry_results.csv
```

## Output

Output CSV columns:
- `email`, `status`, `user_id`, `http_status`, `filter`, `totalResults`, `detail`, `error`

Status values:
- `resolved` (dry-run only)
- `deleted`
- `not_found`
- `not_found_on_delete`
- `error`

Run summary printed at completion:
- `elapsed`
- `rows_per_sec`
- `retry_count`
- `input_rows`
- counts by status

Output row order matches the deduplicated input order.

## Release checklist (recommended runbook)

1. Install deps: `python3 -m pip install -r requirements.txt`
2. Run sample dry-run: `--dry-run` on a small CSV and inspect statuses.
3. Run full dry-run and confirm expected `resolved/not_found` distribution.
4. Execute delete with `--confirm-delete`.
5. Re-run only failures via `--failed-only-from <prior_results.csv>`.
6. Archive output CSVs for audit trail.

## Safety and troubleshooting

- Delete mode is blocked unless `--confirm-delete` is provided.
- Keep tokens out of chat/email/tickets; rotate immediately if exposed.
- `401/403`: token lacks required permissions.
- Frequent `429`: reduce `--workers`.
- All `not_found`: verify `orgId` and email values against SCIM `userName`.
- `400 invalidFilter`: script intentionally uses `userName` for tenant compatibility.
