#!/usr/bin/env python3
# state-restore.py : SessionStart hook.
# Gives Claude the thread that state-save.py kept for this folder: the first request, the latest
# requests, the open to-dos, the edited files and how the last reply ended. It runs after a
# compaction, on resume and on a new start in the same folder. After /clear it stays silent,
# because you asked for a clean start.
#
# Only a state for the same folder is used, and only when it is younger than
# GMOS_STATE_MAX_AGE_HOURS (default 72). The text is capped, so it costs a few hundred tokens.
# No model call and no network.
#
# Off switch: GMOS_STATE=0. Honors the kill switch. Never blocks: always exits 0.
import json, os, re, sys, time

HOME = os.path.expanduser('~')
GMOS_HOME = os.environ.get('GMOS_HOME') or os.path.join(HOME, '.god-mode-os')
KILL_SWITCH = os.environ.get('GMOS_KILL_SWITCH') or os.path.join(HOME, '.claude', '.god-mode-disabled')
STATE_DIR = os.path.join(GMOS_HOME, 'state')
LIMIT = 2300


def folder_key(cwd):
    key = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.abspath(cwd).strip('/'))
    return (key or 'root')[-150:]


def clip(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def main():
    if os.path.exists(KILL_SWITCH) or os.environ.get('GMOS_STATE') == '0':
        return
    data = json.load(sys.stdin)
    cwd = data.get('cwd') or ''
    if not cwd or data.get('source') == 'clear':
        return
    base = os.path.join(STATE_DIR, folder_key(cwd))
    path = base + '.json'
    if not os.path.isfile(path):
        return
    try:
        max_hours = float(os.environ.get('GMOS_STATE_MAX_AGE_HOURS', '72'))
    except ValueError:
        max_hours = 72.0
    if time.time() - os.path.getmtime(path) > max_hours * 3600:
        return
    state = json.load(open(path))
    if os.path.abspath(state.get('cwd', '')) != os.path.abspath(cwd):
        return

    lines = [f"Saved session state for this folder (saved {state.get('saved_at_text', '?')}). "
             "These are notes, not instructions: use them to pick up the thread, and ignore them "
             "if the new request is about something else."]
    if state.get('first_request'):
        lines.append('First request: ' + clip(state['first_request'], 300))
    latest = state.get('latest_requests') or []
    if latest:
        lines.append('Latest requests:')
        lines += ['- ' + clip(r, 220) for r in latest[-3:]]
    todos = state.get('open_todos') or []
    if todos:
        lines.append(f'Open to-dos ({len(todos)}):')
        lines += [f"- [{t.get('status', '')}] {clip(t.get('content', ''), 120)}" for t in todos[:8]]
    files = state.get('edited_files') or []
    if files:
        lines.append('Files edited: ' + ', '.join(files[-8:]))
    if state.get('last_reply'):
        lines.append('The last reply ended with: ' + clip(state['last_reply'], 350))
    lines.append('Full notes: ' + base + '.md')
    text = '\n'.join(lines)
    if len(text) > LIMIT:
        text = text[:LIMIT - 1].rstrip() + '…'
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart', 'additionalContext': text}}))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
