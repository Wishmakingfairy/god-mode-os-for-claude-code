#!/usr/bin/env python3
# state-save.py : PreCompact and SessionEnd hook.
# Saves the thread of the session before Claude Code compacts it away: what you first asked,
# your latest requests, the open to-dos, the files that were edited and how the last reply ended.
# state-restore.py gives part of it back at the next session start in the same project.
#
# No model call and no network: it reads the local transcript and writes two local files,
#   ~/.god-mode-os/state/<project key>.json   (read by state-restore.py)
#   ~/.god-mode-os/state/<project key>.md     (the same, for you to read)
# Nothing is written into your project. The project is the git work tree the session runs in,
# or the session's folder when there is none.
#
# What is kept out:
#   - text Claude Code inserted itself (skill bodies, compaction summaries, hook feedback,
#     system reminders) and tool output: only what a person typed counts as a request
#   - things that look like secrets (API keys, tokens, private keys, a value after a name
#     such as password, DB_PASSWORD, aws_secret_access_key, and "the password is ...") are
#     replaced by [redacted]. This catches the common shapes, not every secret: a password in
#     a plain sentence ("use password X to deploy") or a bare secret with no name beside it stays
# The files hold text from your prompts, so they are readable by you only (mode 600, folder 700).
#
# Off switch: GMOS_STATE=0. Honors the kill switch. Never blocks: always exits 0.
import hashlib, json, os, re, subprocess, sys, time

HOME = os.path.expanduser('~')
GMOS_HOME = os.environ.get('GMOS_HOME') or os.path.join(HOME, '.god-mode-os')
KILL_SWITCH = os.environ.get('GMOS_KILL_SWITCH') or os.path.join(HOME, '.claude', '.god-mode-disabled')
STATE_DIR = os.path.join(GMOS_HOME, 'state')
EDIT_TOOLS = ('Write', 'Edit', 'MultiEdit', 'NotebookEdit')
# Text Claude Code puts into the user turn by itself. None of it is a request from a person.
HARNESS_TAGS = r'system-reminder|command-[a-z-]+|local-command-[a-z-]+|task-notification|user-prompt-submit-hook'
HARNESS_STARTS = ('Stop hook feedback', 'PreToolUse:', 'PostToolUse:', 'Caveat: The messages below',
                  '[Request interrupted', 'This session is being continued from a previous conversation',
                  'Base directory for this skill')
SECRETS = re.compile(
    r'sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}'
    r'|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}'
    r'|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}'
    r'|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,4000}?(?:-----END [A-Z ]*PRIVATE KEY-----|$)')
NAMED_SECRET = re.compile(r'(?i)((?<![A-Za-z0-9])[A-Za-z0-9_-]*(?:pass(?:word|wd|phrase|code)?|pwd|secret|token'
                          r'|api[_-]?key|access[_-]?key|auth)[A-Za-z0-9_-]*)'
                          r'(\s*(?:[:=]|\bis\b)\s*)(["\']?)[^\s"\']{4,}\3')


def project_folder(cwd):
    """The git work tree the session runs in, else the session's folder. Resolved, so that a
    symlinked path and a sub-folder of the project lead to the same state."""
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
    """A readable name plus a hash of the full path, so that a/b and a_b never share a file."""
    tail = re.sub(r'[^A-Za-z0-9._-]+', '_', project.strip('/'))[-60:] or 'root'
    return tail + '-' + hashlib.sha1(project.encode('utf-8', 'replace')).hexdigest()[:10]


def redact(text):
    text = SECRETS.sub('[redacted]', text)
    return NAMED_SECRET.sub(lambda m: m.group(1) + m.group(2) + '[redacted]', text)


def clip(text, limit):
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def user_text(entry, content):
    """The text a person typed, or ''. Tool results and text that Claude Code inserted are not
    requests."""
    if entry.get('isMeta') or entry.get('isCompactSummary') or entry.get('isVisibleInTranscriptOnly'):
        return ''
    if isinstance(content, str):
        parts = [content]
    elif isinstance(content, list):
        if any(isinstance(c, dict) and c.get('type') == 'tool_result' for c in content):
            return ''
        parts = [c.get('text') or '' for c in content if isinstance(c, dict) and c.get('type') == 'text']
    else:
        return ''
    text = '\n'.join(p for p in parts if isinstance(p, str) and p)
    text = re.sub(r'<(%s)\b.*?</\1>' % HARNESS_TAGS, ' ', text, flags=re.S).strip()
    if not text or text.startswith(HARNESS_STARTS) or re.match(r'<(%s)\b' % HARNESS_TAGS, text):
        return ''
    return text


def read_transcript(path):
    requests, edited, todos, last_reply, tools = [], [], None, '', 0
    with open(path, errors='replace') as fh:
        for line in fh:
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
                text = user_text(entry, content)
                if text:
                    requests.append(text)
            elif role == 'assistant' and isinstance(content, list):
                texts = []
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get('type') == 'text' and isinstance(c.get('text'), str) and c['text'].strip():
                        texts.append(c['text'])
                    elif c.get('type') == 'tool_use':
                        tools += 1
                        inp = c.get('input') if isinstance(c.get('input'), dict) else {}
                        if c.get('name') in EDIT_TOOLS:
                            p = inp.get('file_path') or inp.get('notebook_path')
                            if isinstance(p, str) and p:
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
    if not isinstance(transcript, str) or not isinstance(cwd, str) or not transcript or not cwd \
            or not os.path.isfile(transcript):
        return
    requests, edited, todos, last_reply, tools = read_transcript(transcript)
    if not requests:
        return
    open_todos = [{'content': clip(redact(str(t.get('content', ''))), 200), 'status': str(t.get('status', ''))}
                  for t in (todos or []) if isinstance(t, dict) and t.get('status') != 'completed'][:25]
    project = project_folder(cwd)
    state = {
        'saved_at': int(time.time()),
        'saved_at_text': time.strftime('%Y-%m-%d %H:%M'),
        'saved_on': str(data.get('hook_event_name') or ''),
        'cwd': project,
        'session_id': str(data.get('session_id') or ''),
        'first_request': clip(redact(requests[0]), 600),
        'latest_requests': [clip(redact(r), 400) for r in requests[-4:]] if len(requests) > 1 else [],
        'request_count': len(requests),
        'open_todos': open_todos,
        'edited_files': edited[-30:],
        'last_reply': clip(redact(last_reply[-900:]), 800),
        'tool_calls': tools,
    }
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    base = os.path.join(STATE_DIR, folder_key(project))

    def write(path, text):
        tmp = path + '.tmp'
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    write(base + '.json', json.dumps(state, indent=2))
    md = [f"# Session state: {os.path.basename(project) or 'root'}", '',
          f"Saved {state['saved_at_text']} ({state['saved_on'] or 'manual'}). Project folder: {project}", '',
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
