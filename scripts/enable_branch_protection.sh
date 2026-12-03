#!/usr/bin/env bash
# Activate the GitHub `main` Branch Protection Repository Ruleset (REMEDIATION_SPEC.md §7, REQ-CODE-08).
#
# Run ONLY after `.github/workflows/ci.yml` has passed on `main` and `anki-german verify-pr <PR#>`
# has been verified on a smoke PR so both status check contexts (`ci`, `local-hardware-verify`)
# exist on GitHub.
#
# Usage:
#   ./scripts/enable_branch_protection.sh           # dry-run (prints exact gh api payload)
#   ./scripts/enable_branch_protection.sh --apply   # creates the active ruleset on GitHub

set -euo pipefail

ENDPOINT="repos/wblakecaldwell/anki-german-roots-first/rulesets"
PAYLOAD=$(cat <<'EOF'
{
  "name": "Protect main (v1.0 release & community PRs)",
  "target": "branch",
  "enforcement": "active",
  "conditions": {
    "ref_name": {
      "include": ["refs/heads/main"],
      "exclude": []
    }
  },
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 0,
        "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": false,
        "require_last_push_approval": false,
        "required_review_thread_resolution": true
      }
    },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "ci" },
          { "context": "local-hardware-verify" }
        ]
      }
    }
  ]
}
EOF
)

if [[ "${1:-}" != "--apply" ]]; then
  echo "[dry-run] Would run:"
  echo "  gh api --method POST ${ENDPOINT} --input -"
  echo ""
  echo "${PAYLOAD}"
  echo ""
  echo "Re-run with --apply to activate Branch Protection."
  exit 0
fi

printf '%s\n' "${PAYLOAD}" | gh api --method POST "${ENDPOINT}" --input -
echo "Branch Protection ruleset activated on wblakecaldwell/anki-german-roots-first (main)."
