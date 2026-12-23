#!/bin/bash
# Every check for Glovebox. Run before each release: bash tools/check.sh
cd "$(dirname "$0")/.."
PASS=(); FAIL=()
run() { local n="$1"; shift; if out="$("$@" 2>&1)"; then PASS+=("$n"); else FAIL+=("$n"); printf '\n--- %s ---\n%s\n' "$n" "$out"; fi; }
run "app kit unchanged" sh -c 'sha256sum --quiet -c deploy/appkit.sha256'
run "shell syntax" bash -n deploy/install.sh deploy/glovebox-update deploy/glovebox-cli.sh tools/check.sh
run "python compiles (3.9+)" python3 -c 'import ast, pathlib; [ast.parse(p.read_text(), feature_version=(3, 9)) for p in pathlib.Path(".").rglob("*.py")]'
run "tests" python3 -m pytest -q -p no:cacheprovider tests
run "no secrets or data in the repo" sh -c '! git ls-files | grep -E "(^|/)\.env$|\.db$|(^|/)data/"'
echo; for p in "${PASS[@]}"; do echo "PASS  $p"; done; for f in "${FAIL[@]}"; do echo "FAIL  $f"; done
echo "${#PASS[@]} passed, ${#FAIL[@]} failed"; [ ${#FAIL[@]} -eq 0 ]
