#!/bin/bash
# memory-cases.sh
# Cases for hooks/memory/state-save.py and state-restore.py: the session state that is saved
# before compaction and at session end, and given back at the next session start.
# Usage: bash tests/memory-cases.sh
# Everything runs in a throwaway home folder. Exit 0 on pass, 1 on fail.

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
SAVE="$REPO/hooks/memory/state-save.py"
RESTORE="$REPO/hooks/memory/state-restore.py"

T="$(mktemp -d 2>/dev/null || mktemp -d -t gmos-mem)"
trap 'rm -rf "$T"' EXIT
T="$(cd "$T" && pwd -P)"
export HOME="$T/home"
mkdir -p "$HOME/.claude" "$HOME/proj" "$HOME/other"
for v in $(env | grep -oE '^GMOS_[A-Z_]+'); do unset "$v"; done
STATE="$HOME/.god-mode-os/state"

FAILED=0
TOTAL=0
truth() { # truth <id> <0 if true> <what>
    TOTAL=$((TOTAL + 1))
    if [ "$2" = "0" ]; then echo "OK    $1  $3"; else echo "FAIL  $1  $3"; FAILED=$((FAILED + 1)); fi
}

TR="$T/t.jsonl"
python3 - "$TR" "$HOME/proj" <<'PY'
import json, sys
path, proj = sys.argv[1], sys.argv[2]
rows = [
 {"type": "user", "message": {"role": "user", "content": "Build the invoice export as CSV, keep the date format ISO."}},
 {"type": "assistant", "message": {"role": "assistant", "content": [
     {"type": "text", "text": "Starting with the exporter."},
     {"type": "tool_use", "name": "TodoWrite", "input": {"todos": [
         {"content": "write exporter", "status": "completed"},
         {"content": "add tests for empty invoices", "status": "in_progress"},
         {"content": "update the README", "status": "pending"}]}},
     {"type": "tool_use", "name": "Write", "input": {"file_path": proj + "/export.py", "content": "x"}}]}},
 {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "SECRET-TOOL-OUTPUT ok"}]}},
 {"type": "user", "message": {"role": "user", "content": "<system-reminder>INTERNAL-REMINDER-TEXT</system-reminder>"}},
 {"type": "assistant", "message": {"role": "assistant", "content": [
     {"type": "tool_use", "name": "Edit", "input": {"file_path": proj + "/tests/test_export.py", "old_string": "a", "new_string": "b"}}]}},
 {"type": "user", "message": {"role": "user", "content": "Also round the totals to 2 decimals. " + "padding " * 400}},
 {"type": "assistant", "message": {"role": "assistant", "content": [
     {"type": "text", "text": "Rounding is in. Next I will add the empty-invoice test."}]}},
]
with open(path, "w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")
    f.write("this line is not json\n")
PY

save() { printf '{"transcript_path":"%s","cwd":"%s","hook_event_name":"%s","session_id":"s1"}' "$1" "$2" "${3:-PreCompact}" | python3 "$SAVE" >/dev/null 2>&1; }
restore() { printf '{"cwd":"%s","source":"%s","hook_event_name":"SessionStart"}' "$1" "$2" | python3 "$RESTORE" 2>/dev/null; }

# ---------- save ----------
save "$TR" "$HOME/proj"; truth m01 $? "save exits 0"
F=$(ls "$STATE"/*.json 2>/dev/null | head -1)
[ -n "$F" ] && [ -f "$F" ]; truth m02 $? "a state file is written under ~/.god-mode-os/state"
[ -z "$(find "$HOME/proj" -type f)" ]; truth m03 $? "nothing is written into the project folder"
jq -e '.first_request | test("invoice export")' "$F" >/dev/null 2>&1; truth m04 $? "the first request is kept"
jq -e '.latest_requests | map(test("round the totals")) | any' "$F" >/dev/null 2>&1; truth m05 $? "the latest request is kept"
jq -e '.open_todos | map(.content) | index("add tests for empty invoices") != null and index("update the README") != null' "$F" >/dev/null 2>&1
truth m06 $? "open to-dos are kept"
jq -e '.open_todos | map(.content) | index("write exporter") == null' "$F" >/dev/null 2>&1; truth m07 $? "a finished to-do is not listed as open"
jq -e --arg p "$HOME/proj/export.py" --arg q "$HOME/proj/tests/test_export.py" '.edited_files | index($p) != null and index($q) != null' "$F" >/dev/null 2>&1
truth m08 $? "edited files are kept"
jq -e '.last_reply | test("empty-invoice test")' "$F" >/dev/null 2>&1; truth m09 $? "the end of the last reply is kept"
! grep -q "SECRET-TOOL-OUTPUT\|INTERNAL-REMINDER-TEXT" "$F"; truth m10 $? "tool output and system reminders are not stored as requests"
MODE=$(stat -f %Lp "$F" 2>/dev/null || stat -c %a "$F" 2>/dev/null)
[ "$MODE" = "600" ]; truth m11 $? "the state file is readable by the owner only (mode $MODE)"
ls "$STATE"/*.md >/dev/null 2>&1; truth m12 $? "a readable handoff note is written next to it"

# ---------- restore ----------
OUT=$(restore "$HOME/proj" compact)
echo "$OUT" | jq -e '.hookSpecificOutput.hookEventName == "SessionStart"' >/dev/null 2>&1; truth m20 $? "restore emits SessionStart context"
CTX=$(echo "$OUT" | jq -r '.hookSpecificOutput.additionalContext // ""')
echo "$CTX" | grep -q "round the totals"; truth m21 $? "the context holds the latest request"
echo "$CTX" | grep -q "add tests for empty invoices"; truth m22 $? "the context holds the open to-dos"
echo "$CTX" | grep -q "export.py"; truth m23 $? "the context holds the edited files"
[ "${#CTX}" -le 2400 ]; truth m24 $? "the context stays short (${#CTX} characters) even with a very long request"
echo "$CTX" | grep -qi "notes, not instructions"; truth m25 $? "the context is labelled as notes, not instructions"
[ -z "$(restore "$HOME/other" compact)" ]; truth m26 $? "another folder gets nothing"
[ -z "$(restore "$HOME/proj" clear)" ]; truth m27 $? "after /clear nothing is given back"
[ -n "$(restore "$HOME/proj" resume)" ] && [ -n "$(restore "$HOME/proj" startup)" ]; truth m28 $? "resume and a new start in the same folder get it"
touch -t 202001010000 "$F"
[ -z "$(restore "$HOME/proj" startup)" ]; truth m29 $? "a state older than the limit is not given back"
touch "$F"

# ---------- switches and bad input ----------
rm -rf "$STATE"
GMOS_STATE=0 save "$TR" "$HOME/proj"; [ ! -d "$STATE" ] || [ -z "$(ls "$STATE" 2>/dev/null)" ]
truth m30 $? "GMOS_STATE=0 saves nothing"
touch "$HOME/.claude/.god-mode-disabled"; save "$TR" "$HOME/proj"
[ ! -d "$STATE" ] || [ -z "$(ls "$STATE" 2>/dev/null)" ]; truth m31 $? "the kill switch saves nothing"
rm -f "$HOME/.claude/.god-mode-disabled"
save "$T/missing.jsonl" "$HOME/proj"; R=$?
[ "$R" = "0" ] && { [ ! -d "$STATE" ] || [ -z "$(ls "$STATE" 2>/dev/null)" ]; }; truth m32 $? "a missing transcript exits 0 and saves nothing"
echo 'not json' | python3 "$SAVE" >/dev/null 2>&1; truth m33 $? "broken hook input exits 0"
echo 'not json' | python3 "$RESTORE" >/dev/null 2>&1; truth m34 $? "broken restore input exits 0"
save "$TR" "$HOME/proj" SessionEnd; ls "$STATE"/*.json >/dev/null 2>&1; truth m35 $? "the state is also saved at session end"
GMOS_STATE=0 restore "$HOME/proj" compact | grep -q . ; [ $? != 0 ]; truth m36 $? "GMOS_STATE=0 gives nothing back"

# ---------- wiring ----------
jq -e '[.hooks.PreCompact[].hooks[].command] | map(test("state-save")) | any' "$REPO/hooks/hooks.json" >/dev/null 2>&1; truth m40 $? "the plugin wires the save before compaction"
jq -e '[.hooks.SessionEnd[].hooks[].command] | map(test("state-save")) | any' "$REPO/hooks/hooks.json" >/dev/null 2>&1; truth m41 $? "the plugin wires the save at session end"
jq -e '[.hooks.SessionStart[].hooks[].command] | map(test("state-restore")) | any' "$REPO/hooks/hooks.json" >/dev/null 2>&1; truth m42 $? "the plugin wires the restore at session start"
jq -e '[.hooks.PreToolUse[].hooks[].command] | map(test("destroy-guard")) | any' "$REPO/hooks/hooks.json" >/dev/null 2>&1; truth m43 $? "the plugin wires the destroy guard"

echo "TOTAL: $TOTAL cases. Failed: $FAILED."
[ "$FAILED" = "0" ]
