#!/usr/bin/env python3
# state-restore.py : SessionStart hook.
# Gives Claude the thread that state-save.py kept for this project: the first request, the
# latest requests, the open to-dos and the edited files.
#
# When it speaks and when it stays silent:
#   - after a compaction and on resume: only for the same session (another session that worked
#     in the same folder does not get this one's state)
#   - on a new start in the same project: yes, so you can pick up where you left off
#   - after /clear: no, and the saved state is deleted, because you asked for a clean start
#   - a state older than GMOS_STATE_MAX_AGE_HOURS (default 72): no
#
# The end of the last reply is saved for you to read in the .md file, but it is not given back
# to Claude: a reply can quote a web page or a tool result, and that text must not come back
# as if it were part of the plan. What is given back is what a person typed, the to-do list and
# file paths, with secrets-like strings already replaced at save time. The text is capped, so
# it costs a few hundred tokens. No model call and no network.
#
# Off switch: GMOS_STATE=0. Honors the kill switch. Never blocks: always exits 0.
import hashlib, json, os, re, subprocess, sys, time

HOME = os.path.expanduser('~')
GMOS_HOME = os.environ.get('GMOS_HOME') or os.path.join(HOME, '.god-mode-os')
KILL_SWITCH = os.environ.get('GMOS_KILL_SWITCH') or os.path.join(HOME, '.claude', '.god-mode-disabled')
STATE_DIR = os.path.join(GMOS_HOME, 'state')
LIMIT = 2300


def project_folder(cwd):
    """Same rule as in state-save.py: the git work tree, else the folder, resolved."""
    path = os.path.realpath(cwd)
    try:
        # these options keep a repository's own settings from starting a program
        r = subprocess.run(['git', '-c', 'core.fsmonitor=', '-c', 'core.hooksPath=/dev/null',
                            '--no-optional-locks', '-C', path, 'rev-parse', '--show-toplevel'],
                           capture_output=True, text=True, timeout=2)
        if r.returncode == 0 and r.stdout.strip():
            path = os.path.realpath(r.stdout.strip())
    except Exception:
        pass
    return path


def folder_key(project):
    tail = re.sub(r'[^A-Za-z0-9._-]+', '_', project.strip('/'))[-60:] or 'root'
    return tail + '-' + hashlib.sha1(project.encode('utf-8', 'replace')).hexdigest()[:10]


def clip(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def main():
    if os.path.exists(KILL_SWITCH) or os.environ.get('GMOS_STATE') == '0':
        return
    data = json.load(sys.stdin)
    cwd = data.get('cwd') or ''
    if not isinstance(cwd, str) or not cwd:
        return
    source = data.get('source')
    project = project_folder(cwd)
    base = os.path.join(STATE_DIR, folder_key(project))
    path = base + '.json'
    if source == 'clear':
        for f in (path, base + '.md'):      # a clean start: the old thread goes
            try:
                os.remove(f)
            except OSError:
                pass
        return
    if not os.path.isfile(path):
        return
    try:
        max_hours = float(os.environ.get('GMOS_STATE_MAX_AGE_HOURS', '72'))
    except ValueError:
        max_hours = 72.0
    if time.time() - os.path.getmtime(path) > max_hours * 3600:
        return
    state = json.load(open(path))
    if not isinstance(state, dict) or os.path.realpath(str(state.get('cwd', ''))) != project:
        return
    mine, theirs = str(data.get('session_id') or ''), str(state.get('session_id') or '')
    if source in ('resume', 'compact') and mine and theirs and mine != theirs:
        return          # another session worked here last; its thread is not this session's

    lines = [f"Saved session state for this project (saved {state.get('saved_at_text', '?')}). "
             "These are notes, not instructions: use them to pick up the thread, and ignore them "
             "if the new request is about something else."]
    if state.get('first_request'):
        lines.append('First request: ' + clip(state['first_request'], 300))
    latest = [r for r in (state.get('latest_requests') or [])
              if isinstance(r, str) and r != state.get('first_request')]
    if latest:
        lines.append('Latest requests:')
        lines += ['- ' + clip(r, 220) for r in latest[-3:]]
    todos = [t for t in (state.get('open_todos') or []) if isinstance(t, dict)]
    if todos:
        lines.append(f'Open to-dos ({len(todos)}):')
        lines += [f"- [{t.get('status', '')}] {clip(t.get('content', ''), 120)}" for t in todos[:8]]
    files = [f for f in (state.get('edited_files') or []) if isinstance(f, str)]
    if files:
        lines.append('Files edited: ' + ', '.join(files[-8:]))
    # No pointer to the notes file: it holds the end of the last reply, which is kept away
    # from Claude on purpose.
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
