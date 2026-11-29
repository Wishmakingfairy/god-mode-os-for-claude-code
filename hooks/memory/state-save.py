#!/usr/bin/env python3
# state-save.py : PreCompact and SessionEnd hook.
# Saves the thread of the session before Claude Code compacts it away: what you first asked,
# your latest requests, the open to-dos, the files that were edited and how the last reply ended.
# state-restore.py gives it back at the next session start in the same folder.
#
# No model call and no network: it reads the local transcript and writes two local files,
#   ~/.god-mode-os/state/<folder key>.json   (read by state-restore.py)
#   ~/.god-mode-os/state/<folder key>.md     (the same, for you to read)
# Nothing is written into your project. The files hold text from your prompts, so they are
# readable by you only (mode 600).
#
# Off switch: GMOS_STATE=0. Honors the kill switch. Never blocks: always exits 0.
import json, os, re, sys, time

HOME = os.path.expanduser('~')
GMOS_HOME = os.environ.get('GMOS_HOME') or os.path.join(HOME, '.god-mode-os')
KILL_SWITCH = os.environ.get('GMOS_KILL_SWITCH') or os.path.join(HOME, '.claude', '.god-mode-disabled')
STATE_DIR = os.path.join(GMOS_HOME, 'state')
EDIT_TOOLS = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
MAX_LINES = 200000


def folder_key(cwd):
    key = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.abspath(cwd).strip('/'))
    return (key or 'root')[-150:]


def clip(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def user_text(content):
    """The text a person typed. Tool results and injected reminders are not requests."""
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        if any(isinstance(c, dict) and c.get('type') == 'tool_result' for c in content):
            return ''
        parts = [c.get('text', '') for c in content if isinstance(c, dict) and c.get('type') == 'text']
    else:
        return ''
    text = '\n'.join(p for p in parts if p)
    text = re.sub(r'<(system-reminder|command-[a-z-]+|local-command-[a-z-]+|task-notification)\b.*?</\1>', ' ',
                  text, flags=re.S)
    text = text.strip()
    if not text or text.startswith('<'):
        return ''
    return text


def read_transcript(path):
    requests, edited, todos, last_reply, tools = [], [], None, '', 0
    with open(path, errors='replace') as fh:
        for n, line in enumerate(fh):
            if n > MAX_LINES:
                break
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except Exception:
                continue
            if not isinstance(entry, dict) or entry.get('isSidechain'):
                continue
            msg = entry.get('message') if isinstance(entry.get('message'), dict) else entry
            role, content = msg.get('role'), msg.get('content')
            if role == 'user':
                text = user_text(content)
                if text:
                    requests.append(text)
            elif role == 'assistant' and isinstance(content, list):
                texts = []
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get('type') == 'text' and c.get('text', '').strip():
                        texts.append(c['text'])
                    elif c.get('type') == 'tool_use':
                        tools += 1
                        inp = c.get('input') if isinstance(c.get('input'), dict) else {}
                        if c.get('name') in EDIT_TOOLS:
                            p = inp.get('file_path') or inp.get('notebook_path')
                            if p:
                                if p in edited:
                                    edited.remove(p)
                                edited.append(p)
                        elif c.get('name') == 'TodoWrite' and isinstance(inp.get('todos'), list):
                            todos = inp['todos']
                if texts:
                    last_reply = '\n'.join(texts)
            elif role == 'assistant' and isinstance(content, str) and content.strip():
                last_reply = content
    return requests, edited, todos, last_reply, tools


def main():
    if os.path.exists(KILL_SWITCH) or os.environ.get('GMOS_STATE') == '0':
        return
    data = json.load(sys.stdin)
    transcript = data.get('transcript_path') or ''
    cwd = data.get('cwd') or ''
    if not transcript or not cwd or not os.path.isfile(transcript):
        return
    requests, edited, todos, last_reply, tools = read_transcript(transcript)
    if not requests:
        return
    open_todos = [{'content': clip(t.get('content', ''), 200), 'status': t.get('status', '')}
                  for t in (todos or []) if isinstance(t, dict) and t.get('status') != 'completed'][:25]
    state = {
        'saved_at': int(time.time()),
        'saved_at_text': time.strftime('%Y-%m-%d %H:%M'),
        'saved_on': data.get('hook_event_name') or '',
        'cwd': os.path.abspath(cwd),
        'session_id': data.get('session_id') or '',
        'first_request': clip(requests[0], 600),
        'latest_requests': [clip(r, 400) for r in requests[-4:]] if len(requests) > 1 else [],
        'request_count': len(requests),
        'open_todos': open_todos,
        'edited_files': edited[-30:],
        'last_reply': clip(last_reply[-900:], 800),
        'tool_calls': tools,
    }
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    base = os.path.join(STATE_DIR, folder_key(cwd))

    def write(path, text):
        tmp = path + '.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    write(base + '.json', json.dumps(state, indent=2))
    md = [f"# Session state: {os.path.basename(state['cwd']) or 'root'}", '',
          f"Saved {state['saved_at_text']} ({state['saved_on'] or 'manual'}). Folder: {state['cwd']}", '',
          '## First request', state['first_request'], '']
    if state['latest_requests']:
        md += ['## Latest requests'] + [f'- {r}' for r in state['latest_requests']] + ['']
    if open_todos:
        md += ['## Open to-dos'] + [f"- [{t['status']}] {t['content']}" for t in open_todos] + ['']
    if state['edited_files']:
        md += ['## Files edited'] + [f'- {p}' for p in state['edited_files']] + ['']
    if state['last_reply']:
        md += ['## The last reply ended with', state['last_reply'], '']
    write(base + '.md', '\n'.join(md))


if __name__ == '__main__':
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
