#!/usr/bin/env bash
# Developer helper for advanced_backend_theme: install, upgrade, test, screenshots.
#
#   tools/dev.sh install  <db>          install the module
#   tools/dev.sh update   <db>          upgrade it (after changing its files)
#   tools/dev.sh test     <db> [tags]   run its tests (default: all of them)
#   tools/dev.sh shots    <db>          screenshots of every layout, light and dark
#   tools/dev.sh copilot-deps           install the Python package the AI copilot needs
#
# Options (before the command): --ee  use Odoo Enterprise (enterprise addons first)
#
# Browser tests that are skipped because Chrome did not start in time are run
# again (up to 3 times). The server runs on test ports, never on your own
# server's: set MBT_HTTP_PORT / MBT_GEVENT_PORT to change them (8071 / 8073).
#
# Paths are found from this file (custom_addons/advanced_backend_theme/tools); set
# ODOO_DIR, ODOO_PYTHON, ODOO_CONF or ODOO_ENTERPRISE to override them.
set -euo pipefail

MODULE=advanced_backend_theme
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ODOO_DIR="${ODOO_DIR:-$(cd "$HERE/../../.." && pwd)}"
ODOO_PYTHON="${ODOO_PYTHON:-$ODOO_DIR/venv/bin/python}"
ODOO_CONF="${ODOO_CONF:-$ODOO_DIR/odoo.conf}"
ODOO_ENTERPRISE="${ODOO_ENTERPRISE:-$ODOO_DIR/enterprise-20.0}"
HTTP_PORT="${MBT_HTTP_PORT:-8071}"
GEVENT_PORT="${MBT_GEVENT_PORT:-8073}"
RETRIES=3

die() { echo "dev.sh: $*" >&2; exit 1; }
usage() { sed -n '2,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

EE=0
while [[ "${1:-}" == --* ]]; do
    case "$1" in
        --ee) EE=1 ;;
        --help) usage ;;
        *) die "unknown option $1" ;;
    esac
    shift
done
COMMAND="${1:-}"
[[ -n "$COMMAND" ]] || usage 1
shift

[[ -x "$ODOO_PYTHON" ]] || die "no Python at $ODOO_PYTHON (set ODOO_PYTHON)"
[[ -f "$ODOO_DIR/odoo-bin" ]] || die "no odoo-bin in $ODOO_DIR (set ODOO_DIR)"

odoo() {
    local args=(-c "$ODOO_CONF" --http-port "$HTTP_PORT" --gevent-port "$GEVENT_PORT" --stop-after-init)
    if (( EE )); then
        [[ -d "$ODOO_ENTERPRISE" ]] || die "no Enterprise addons at $ODOO_ENTERPRISE (set ODOO_ENTERPRISE)"
        args+=(--addons-path "$ODOO_ENTERPRISE,$ODOO_DIR/addons,$ODOO_DIR/custom_addons")
    fi
    (cd "$ODOO_DIR" && "$ODOO_PYTHON" odoo-bin "${args[@]}" "$@")
}

# Runs tests; reruns the ones Chrome failed to start for. Prints a summary.
run_tests() {
    local db="$1" tags="$2" update="$3" log
    log="$(mktemp -t mbt_tests_XXXX.log)"
    local extra=()
    [[ "$update" == 1 ]] && extra=(-u "$MODULE")
    echo "Running tests on $db ($tags), log: $log"
    odoo -d "$db" "${extra[@]}" --test-tags "$tags" >"$log" 2>&1 || true
    local result
    result="$(grep -E 'odoo.tests.result: ' "$log" | tail -1 | sed 's/.*odoo.tests.result: //')"
    echo "  ${result:-no result (see the log)}"
    local failed=0
    grep -qE "odoo.tests.result: 0 failed, 0 error" "$log" || failed=1

    # A spec without a tag selects standard tests only: keep a plain tag
    # (e.g. mbt_screenshots, whose tests are not standard) in front.
    local tag=""
    [[ "$tags" =~ ^[A-Za-z0-9_]+$ ]] && tag="$tags"
    for (( attempt = 1; attempt <= RETRIES; attempt++ )); do
        local skipped names
        names="$(grep -oE "skipped (Test[A-Za-z0-9_]+\.test_[A-Za-z0-9_]+) : Failed to detect chrome" "$log" \
                 | awk '{print $2}' | sort -u | paste -sd, -)" || true  # none: grep finds nothing
        [[ -n "$names" ]] || break
        skipped="$(tr , '\n' <<<"$names" | sed "s#^#$tag/$MODULE:#" | paste -sd, -)"
        echo "  Chrome did not start for: $names - running again ($attempt/$RETRIES)"
        odoo -d "$db" --test-tags "$skipped" >"$log" 2>&1 || true
        result="$(grep -E 'odoo.tests.result: ' "$log" | tail -1 | sed 's/.*odoo.tests.result: //')"
        echo "  ${result:-no result (see the log)}"
        grep -qE "odoo.tests.result: 0 failed, 0 error" "$log" || failed=1
    done
    if grep -qE "skipped .* : Failed to detect chrome" "$log"; then
        echo "  Some browser tests were still skipped: Chrome did not start (see $log)."
    fi
    return "$failed"
}

case "$COMMAND" in
    install|update)
        db="${1:?usage: dev.sh $COMMAND <db>}"
        flag=-i; [[ "$COMMAND" == update ]] && flag=-u
        echo "${COMMAND^} $MODULE on $db..."
        odoo -d "$db" "$flag" "$MODULE" >/dev/null 2>&1 \
            || die "failed: run odoo-bin -d $db $flag $MODULE --stop-after-init to see why"
        echo "Done. Restart your Odoo server to load the new files."
        ;;
    test)
        db="${1:?usage: dev.sh test <db> [tags]}"
        run_tests "$db" "${2:-/$MODULE}" 1
        ;;
    shots)
        db="${1:?usage: dev.sh shots <db>}"
        # Odoo's --screenshots option (/tmp/odoo_tests unless odoo.conf says otherwise).
        base="$(sed -nE 's/^screenshots[[:space:]]*=[[:space:]]*//p' "$ODOO_CONF" | tail -1)"
        dir="${base:-/tmp/odoo_tests}/$db/screenshots"
        rm -f "${dir:?}"/mbt_*.png
        run_tests "$db" mbt_screenshots 1 || true
        count="$(find "$dir" -name 'mbt_*.png' 2>/dev/null | wc -l)"
        echo "$count screenshots in $dir"
        ;;
    copilot-deps)
        "$ODOO_PYTHON" -m pip install --quiet anthropic && echo "anthropic installed in $(dirname "$ODOO_PYTHON")"
        ;;
    *)
        usage 1
        ;;
esac
