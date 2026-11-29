#!/usr/bin/env python3
# destroy-guard.py : PreToolUse hook on Bash.
# Stops the shell commands that cause the losses people report most with coding agents:
# a recursive delete of the home folder or the whole project, a hard git reset over unsaved
# work, a dropped database, a destroyed cloud setup.
#
# It only fires when there is something to lose:
#   - rm -r on the root, the home folder, a folder directly under home, the project folder or
#     its parents, the .git folder, a path outside the project, or a target it cannot resolve
#   - git reset --hard, checkout ., restore ., checkout -f: only when the work tree has changes
#   - git clean -f, git stash drop/clear, git push --force (--force-with-lease passes)
#   - DROP DATABASE/TABLE/SCHEMA, TRUNCATE, DELETE without WHERE, sent through a database client
#   - terraform destroy, docker volume prune, kubectl delete namespace, aws s3 rb/rm --recursive,
#     mkfs, dd onto a device
# Deleting a build folder inside the project, a temp folder, or single files passes.
#
# Opt-in. Switch it on:  touch ~/.god-mode-os/destroy-guard-on   (or set GMOS_DESTROY_GUARD=1)
# GMOS_DESTROY_GUARD=0 forces it off. Honors the kill switch and GMOS_ADMIN_OVERRIDE=1.
# It reads words, not intent. A command hidden in a script file, an alias or a variable gets
# past it. A command it cannot check in full (unbalanced quotes, too long, too nested, an error
# inside the guard) is stopped when it holds one of the destructive words, and passes otherwise.
# Exit 0 = allow. Exit 2 + stderr = block.
import json, os, re, shlex, subprocess, sys, time

HOME = os.path.expanduser('~').rstrip('/') or '/'
GMOS_HOME = os.environ.get('GMOS_HOME') or os.path.join(HOME, '.god-mode-os')
KILL_SWITCH = os.environ.get('GMOS_KILL_SWITCH') or os.path.join(HOME, '.claude', '.god-mode-disabled')
EVENT_LOG = os.environ.get('GMOS_EVENT_LOG') or os.path.join(GMOS_HOME, 'events.jsonl')

TEMP_ROOTS = ('/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp', '/var/folders', '/private/var/folders')
WRAPPERS = {'sudo', 'command', 'time', 'nohup', 'nice', 'env', 'exec', 'builtin', 'doas'}
# Words of the shell language that stand in front of a command: `then rm ...`, `do git ...`.
KEYWORDS = {'if', 'then', 'else', 'elif', 'while', 'until', 'do', '!', '{', '(', 'time', 'coproc'}
# Programs that start another program given in their arguments: `timeout 5 rm ...`,
# `xargs rm ...`. The command they start is looked for among their arguments.
LAUNCHERS = {'timeout', 'gtimeout', 'xargs', 'gxargs', 'stdbuf', 'ionice', 'caffeinate', 'watch',
             'parallel', 'setsid', 'chronic', 'unbuffer', 'flock', 'strace', 'ltrace', 'chroot'}
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
DB_CLIENTS = {'psql', 'mysql', 'mariadb', 'sqlite3', 'sqlcmd', 'clickhouse-client', 'duckdb', 'cockroach',
              'mongosh', 'mongo', 'redis-cli'}
SQL_DESTROY = re.compile(r'\b(drop\s+(database|schema|table)|truncate(\s+table)?\s+\w'
                         r'|dropDatabase\s*\(|\.drop\s*\(|deleteMany\s*\(\s*\{\s*\}|flushall\b|flushdb\b)', re.I)
SQL_DELETE = re.compile(r'\bdelete\s+from\s+[^;]*', re.I)


# The folder Claude Code runs in. "Inside the project" always means inside this folder, also
# after a cd. Set in main().
ROOT = {'path': None}


class Block(Exception):
    def __init__(self, what, safer):
        self.what, self.safer = what, safer


class TooComplex(Exception):
    """The command needs more work than the guard allows itself."""


# A hook that runs out of time lets the command through. So the guard gives itself a fixed
# amount of work and decides before that runs out.
MAX_SECONDS = 5         # the plugin gives this hook 15 seconds
MAX_SCANS = 2000
MAX_CHARS = 600000
MAX_SUBSTITUTIONS = 80
WORK = {'scans': 0, 'chars': 0}


def spend(text):
    WORK['scans'] += 1
    WORK['chars'] += len(text)
    if WORK['scans'] > MAX_SCANS or WORK['chars'] > MAX_CHARS:
        raise TooComplex()


def real(path):
    try:
        return os.path.realpath(path)
    except Exception:
        return os.path.abspath(path)


def inside(path, root):
    return path == root or path.startswith(root.rstrip('/') + '/')


def is_temp(path):
    """A system temp folder, unless the home folder itself lives there."""
    return any(inside(path, r) for r in TEMP_ROOTS) and not inside(path, real(HOME))


def split_commands(tokens):
    """Split a token list on shell control operators into simple commands.
    Returns (command, joiner): joiner is the operator that follows the command, '' at the end."""
    out, cur = [], []
    for t in tokens:
        # shlex hands back a run of control characters as one token, for example ');'
        if t in ('{', '}') or (t and all(c in ';&|()' for c in t)):
            out.append((cur, t))        # cur may be empty: the operator still counts
            cur = []
        else:
            cur.append(t)
    if cur:
        out.append((cur, ''))
    return out


# Folders the shell may also be in when a command runs. A cd can fail, and then the next
# command runs where the shell was before, unless the two are joined by '&&'.
ALSO_IN = {'folders': []}


MAX_FOLDERS = 8


class Folders:
    """The folders the shell may be in while a command line runs.

    - A cd is applied to every folder in the list.
    - A cd may fail. Then the next command still runs, in the old folder, unless the two are
      joined by '&&'. With '&&' the old folders are only set aside: after the next ';', '||',
      '|', '&' or line break they are possible again, because that part runs either way.
    - A cd inside ( ... ) or $( ... ) does not last beyond the closing bracket.
    - A cd that is part of a pipe or a background job runs in a side process in bash and in
      the shell itself in zsh. So afterwards both the old and the new folder are possible.
    - Too many possibilities count as unknown (None), which stops a relative recursive delete.
    """

    def __init__(self, cwd):
        self.now = [cwd]
        self.aside = []         # old folders set aside by '&&'
        self.chained = False    # the command about to run is joined to the one before by '&&'
        self.saved = []         # states at each open bracket
        self.last = ''          # the operator before the command about to run

    def before_command(self):
        if not self.chained and self.aside:
            for f in self.aside:
                if f not in self.now:
                    self.now.append(f)
            self.aside = []
            if len(self.now) > MAX_FOLDERS:
                self.now = [None]
        return self.now

    def after_command(self, cmd, joiner):
        core = ''.join(c for c in joiner if c not in '(){} \t')
        if cmd:
            moved = []
            for f in self.now:
                g = follow_cd(cmd, f)
                if g not in moved:
                    moved.append(g)
            if moved != self.now:
                side = self.last in ('|', '|&') or core in ('|', '|&', '&') or cmd[0] == 'coproc'
                if core == '&&' and not side:
                    self.aside += [f for f in self.now if f not in moved and f not in self.aside]
                else:
                    moved += [f for f in self.now if f not in moved]
                self.now = moved if len(moved) <= MAX_FOLDERS else [None]
        for c in joiner:
            if c == '(':
                self.saved.append((list(self.now), list(self.aside)))
            elif c == ')' and self.saved:
                self.now, self.aside = self.saved.pop()
        if core:
            self.chained = core == '&&'
            self.last = core


def tokenize(text):
    lex = shlex.shlex(text, posix=True, punctuation_chars=';&|()')
    lex.whitespace_split = True
    lex.commenters = ''
    return list(lex)


def normalize(text):
    """Read the command the way a shell does, as far as this guard needs it.
    Returns (one-line text, here-document bodies as a list of (kind, body, quoted)).
    - a line break outside quotes ends a command, so it becomes ';'
    - a '#' that starts a word outside quotes begins a comment, which is dropped
    - the body of a here-document is taken out of the line, with a set of labels that says
      what it is fed to (see heredoc_kind). The third value says whether the end word was
      quoted; in an unquoted body the shell still runs $( ) and backticks.
    """
    out, bodies, pending = [], [], []
    i, n, quote = 0, len(text), ''
    line_start = 0          # index in out where the current line began
    word_start = True       # True when the next character begins a new word
    arith = 0               # depth of (( ... )), where << is a bit shift
    while i < n:
        ch = text[i]
        if quote:
            # quoted text goes through as it is: no comment is dropped and no here-document
            # is taken out of text whose structure this reader cannot verify
            out.append(ch)
            if ch == '\\' and quote == '"' and i + 1 < n:
                out.append(text[i + 1]); i += 2; continue
            if ch == quote:
                quote = ''
            i += 1; continue
        if ch == '\\' and i + 1 < n:
            if text[i + 1] == '\n':
                i += 2; continue        # line continuation
            out.append(ch); out.append(text[i + 1]); i += 2
            word_start = False          # an escaped character is part of a word
            continue
        if ch in ('"', "'"):
            quote = ch; out.append(ch); i += 1; word_start = False; continue
        if ch == '#' and word_start:
            while i < n and text[i] != '\n':
                i += 1
            continue
        if text.startswith('((', i):
            arith += 1; out.append('(('); i += 2; word_start = True; continue
        if arith and text.startswith('))', i):
            arith -= 1; out.append('))'); i += 2; word_start = True; continue
        if not arith and text.startswith('<<', i) and not text.startswith('<<<', i):
            j = i + 2
            strip_tabs = j < n and text[j] == '-'
            if strip_tabs:
                j += 1
            while j < n and text[j] in ' \t':
                j += 1
            # the end word: everything up to a blank or an operator, quotes and backslashes removed
            word, q, quoted = [], '', False
            while j < n:
                c = text[j]
                if q:
                    if c == q:
                        q = ''
                    else:
                        word.append(c)
                elif c in ('"', "'"):
                    q = c; quoted = True
                elif c == '\\' and j + 1 < n:
                    j += 1; word.append(text[j]); quoted = True
                elif c in ' \t\n;&|()<>':
                    break
                else:
                    word.append(c)
                j += 1
            if word:
                pending.append((''.join(word), strip_tabs, quoted))
                out.append(' ')
                i = j; word_start = True
                continue
        if ch == '\n':
            i += 1
            if pending:
                kind = heredoc_kind(''.join(out[line_start:]))
                for word, strip_tabs, quoted in pending:
                    body, closed = [], False
                    while i < n:
                        j = text.find('\n', i)
                        j = n if j == -1 else j
                        line = text[i:j]
                        i = min(j + 1, n)
                        if (line.lstrip('\t') if strip_tabs else line) == word:
                            closed = True
                            break
                        body.append(line)
                    # an end word that never comes: do not trust that the rest was only text
                    bodies.append((set(kind) if closed else {'commands'}, '\n'.join(body), quoted))
                pending = []
            out.append(' ; ')
            line_start = len(out)
            word_start = True
            continue
        out.append(ch); i += 1
        word_start = ch in ' \t;&|()'
    return ''.join(out), bodies


def substitutions(text):
    """Every piece of text that could be a command inside $( ) or backticks.

    The guard does not trust its own reading of quotes here. Shell quoting has enough corners
    (an apostrophe in double quotes, quotes inside ${ }, $'...') that a reader which skips
    "quoted" text can be led past a real command. So quotes are not used to skip anything:
    every $( and every backtick counts, wherever it stands, and each $( is closed in two ways,
    once counting brackets with quotes in mind and once counting brackets only. Reading too
    much costs a false stop now and then. Reading too little would let a delete through.
    """
    found, seen, n = [], set(), len(text)

    def add(inner):
        if inner.strip() and inner not in seen:
            seen.add(inner)
            found.append(inner)
            if len(found) > MAX_SUBSTITUTIONS:
                raise TooComplex()

    starts = 0
    i = text.find('$(')
    while i != -1:
        if not text.startswith('$((', i):
            starts += 1
            if starts > MAX_SUBSTITUTIONS:
                raise TooComplex()
            for quote_aware in (True, False):
                depth, j, q = 1, i + 2, ''
                while j < n and depth:
                    d = text[j]
                    if q:
                        if d == '\\' and q == '"':
                            j += 1
                        elif d == q:
                            q = ''
                    elif quote_aware and d in ('"', "'"):
                        q = d
                    elif d == '\\':
                        j += 1
                    elif d == '(':
                        depth += 1
                    elif d == ')':
                        depth -= 1
                    j += 1
                add(text[i + 2:j - 1] if depth == 0 else text[i + 2:])
        i = text.find('$(', i + 2)

    # a backtick is escaped only when an odd number of backslashes stands in front of it
    ticks = []
    for k, c in enumerate(text):
        if c == '`':
            run = 0
            while k - run - 1 >= 0 and text[k - run - 1] == '\\':
                run += 1
            if run % 2 == 0:
                ticks.append(k)
    if len(ticks) > 2 * MAX_SUBSTITUTIONS:
        raise TooComplex()
    for k in range(0, len(ticks) - 1):
        add(text[ticks[k] + 1:ticks[k + 1]])
    if len(ticks) % 2 == 1:
        add(text[ticks[-1] + 1:])
    return found


_SIMPLE_ESCAPES = {'n': '\n', 't': '\t', 'r': '\r', 'a': '\a', 'b': '\b', 'e': '\x1b', 'E': '\x1b',
                   'f': '\f', 'v': '\v', '\\': '\\', "'": "'", '"': '"', '?': '?'}


def expand_dollar_quotes(text):
    """Write out $'...' strings the way the shell reads them: \\x72 is r, \\n a line break.
    Otherwise a command name can be spelled in escapes and no reader here would know it.
    The result is put back in plain single quotes, or bare when it holds one itself.
    $"..." is an ordinary double-quoted string, so only the dollar sign goes. One pass."""
    if "$'" not in text and '$"' not in text:
        return text
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith('$"', i):
            i += 1
            continue
        if not text.startswith("$'", i):
            out.append(text[i]); i += 1
            continue
        j, buf = i + 2, []
        while j < n and text[j] != "'":
            c = text[j]
            if c != '\\' or j + 1 >= n:
                buf.append(c); j += 1
                continue
            d = text[j + 1]
            if d in _SIMPLE_ESCAPES:
                buf.append(_SIMPLE_ESCAPES[d]); j += 2
            elif d == 'x':
                m = re.match(r'[0-9A-Fa-f]{1,2}', text[j + 2:j + 4])
                buf.append(chr(int(m.group(0), 16)) if m else 'x'); j += 2 + (len(m.group(0)) if m else 0)
            elif d in 'uU':
                m = re.match(r'[0-9A-Fa-f]{1,%d}' % (4 if d == 'u' else 8), text[j + 2:j + 10])
                try:
                    buf.append(chr(int(m.group(0), 16)) if m else d)
                except (ValueError, OverflowError):
                    buf.append('?')
                j += 2 + (len(m.group(0)) if m else 0)
            elif d in '01234567':
                m = re.match(r'[0-7]{1,3}', text[j + 1:j + 4])
                buf.append(chr(int(m.group(0), 8) & 0xFF)); j += 1 + len(m.group(0))
            elif d == 'c' and j + 2 < n:
                buf.append(chr(ord(text[j + 2]) & 0x1F)); j += 3
            else:
                buf.append(c); buf.append(d); j += 2
        decoded = ''.join(buf)
        out.append(decoded if "'" in decoded else "'" + decoded + "'")
        i = j + 1
    return ''.join(out)


def blind_check(text, cwd):
    """The second reading, done for every command: as if no quote and no backslash were
    there. The text is cut at every control character and line break, and each piece is
    checked with the full rules.

    Shell quoting has too many corners for this guard to be sure where quoted text begins and
    ends (an apostrophe in double quotes, quotes inside ${ } and $( ), $'...', a case pattern
    that closes a bracket early). So it does not rely on that reading alone. The price: a line
    or a bracketed piece that starts with a destructive command is stopped even when it is
    only text, for example inside a quoted here-document. Text that mentions such a command
    in the middle of a sentence passes, because a piece is checked by its first word."""
    plain = text.replace('\\\n', '').replace('\\', '').replace('"', '').replace("'", '')
    where = Folders(cwd)
    parts = re.split(r'([;&|\n(){}`]+)', plain)
    for k in range(0, len(parts), 2):
        words = parts[k].replace('$', ' $').split()
        words = [w for w in words if w != '$']
        joiner = parts[k + 1].replace('\n', ';') if k + 1 < len(parts) else ''
        if words:
            now = where.before_command()
            ALSO_IN['folders'] = now[1:]
            check_simple(words, now[0], text, 0, blind=True)
        where.after_command(words, joiner)
    ALSO_IN['folders'] = []


# Commands that take a here-document as plain text: it goes to a file, a message or a filter.
DATA_SINKS = {'cat', 'tee', 'git', 'gh', 'jq', 'grep', 'wc', 'sort', 'head', 'tail',
              'tr', 'cut', 'diff', 'patch', 'curl', 'mail', 'pbcopy', 'base64', 'shasum', 'md5',
              'md5sum'}
# Commands that run a here-document as a program in another language. The guard cannot read
# those languages, so the body gets the rough check plus the usual delete calls.
CODE_RUNNERS = {'python', 'python3', 'node', 'deno', 'bun', 'ruby', 'perl', 'php', 'osascript'}
CODE_DESTROY = re.compile(
    r'\brmtree\b|\bremovedirs\b|\brmSync\b|\brmdirSync\b|\bfs(\.promises)?\.rm\b|\bDeno\.remove\b'
    r'|\brecursive\s*:\s*true\b|\brm_rf\b|\brm_r\b|\bremove_tree\b'
    r'|[\'"](?:[^\'"\s]*/)?rm[\'"]\s*,\s*(?:[\'"][^\'"]*[\'"]\s*,\s*)*[\'"]-[A-Za-z]*[rR]', re.I)


def heredoc_kind(line):
    """What a here-document on this line is fed to. A set of labels: 'sql:<client>',
    'code:<runner>', or 'commands' when a command on the line is not a known text sink.
    An empty set means plain text. Every label gets its own check.
    A runner or a database client counts wherever it stands in a command, so that
    `uv run python` or `timeout 5 psql` are seen for what they are."""
    kinds = set()
    for part in re.split(r'[;&|]+', line):
        words = part.split()
        while words and (re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', words[0])
                         or os.path.basename(words[0]) in WRAPPERS or words[0].startswith('-')):
            words = words[1:]
        if not words:
            continue
        names = [os.path.basename(w.strip('({')) for w in words]
        for name in names:
            if name in DB_CLIENTS:
                kinds.add('sql:' + name)
            elif name in CODE_RUNNERS:
                kinds.add('code:' + name)
        if names[0] not in DATA_SINKS and names[0] not in DB_CLIENTS and names[0] not in CODE_RUNNERS:
            kinds.add('commands')
        elif names[0] == 'git':
            # git reads text from a here-document for these; anything else (bisect run,
            # rebase --exec, an alias, -c with a command) may hand it to a shell
            sub = next((w for w in names[1:] if not w.startswith('-')), '')
            if sub not in ('commit', 'tag', 'notes', 'apply', 'am', 'hash-object', 'merge', 'stripspace') \
                    or any(w in ('-c', '--exec', '-x') or w.startswith('--exec') for w in names[1:]):
                kinds.add('commands')
    return kinds


# The fallback for a command the guard cannot check in full (unbalanced quotes, out of budget
# or time, unclear quoting, an error of its own). It reads the text as plain words: quotes and
# backslashes are dropped, the text is cut at every control character, and each piece is looked
# through once for the words of a destructive command, wherever in the piece they stand. No
# pattern with a limit that a long command could slip past, and one pass over the text.
_SPLIT = str.maketrans({c: '\n' for c in ';&|(){}`'})
_DROP = str.maketrans('', '', '"\'\\')
_SQL_WORDS = ('drop database', 'drop schema', 'drop table', 'truncate ', 'delete from', 'dropdatabase',
              'flushall', 'flushdb')


def rough(text):
    """A short description of the first destructive thing found in the text, or None."""
    try:
        expanded = expand_dollar_quotes(text)
        if expanded != text:
            text = text + '\n' + expanded       # both spellings
    except Exception:
        pass
    for piece in text.translate(_DROP).translate(_SPLIT).split('\n'):
        words = [w.strip(',[]') for w in piece.split()]
        if not words:
            continue
        names = [w.rsplit('/', 1)[-1] for w in words]
        have = set(names)
        low = ' '.join(piece.lower().split())
        for phrase in _SQL_WORDS:
            if phrase in low:
                return phrase.strip()
        if 'rm' in have:
            k = names.index('rm')
            for w in words[k + 1:]:
                if w == '--recursive' or (w.startswith('-') and not w.startswith('--') and ('r' in w or 'R' in w)):
                    return 'rm ' + w
        if 'find' in have and ('-delete' in have or ('-exec' in have and 'rm' in have)):
            return 'find with a delete'
        if 'git' in have:
            if 'reset' in have and '--hard' in have:
                return 'git reset --hard'
            if 'clean' in have and any(w == '--force' or (w.startswith('-') and not w.startswith('--') and 'f' in w)
                                       for w in words):
                return 'git clean -f'
            if 'stash' in have and ('drop' in have or 'clear' in have):
                return 'git stash drop'
            if 'checkout' in have and ('-f' in have or '--force' in have or '.' in have):
                return 'git checkout over changes'
            if 'restore' in have and '.' in have:
                return 'git restore .'
            if 'push' in have and any(w == '--force' or w.startswith('+')
                                      or (w.startswith('-') and not w.startswith('--') and 'f' in w)
                                      for w in words):
                return 'git push --force'
        if 'dropdb' in have:
            return 'dropdb'
        if any(n.startswith('mkfs') for n in names):
            return 'mkfs'
        if ('terraform' in have or 'tofu' in have) and ('destroy' in have or '-destroy' in have):
            return 'terraform destroy'
        if ('docker' in have or 'docker-compose' in have) and 'down' in have and ('-v' in have or '--volumes' in have):
            return 'compose down -v'
        if 'docker' in have and (('volume' in have and ('prune' in have or 'rm' in have))
                                 or ('system' in have and 'prune' in have)):
            return 'docker volume or system prune'
        if 'kubectl' in have and 'delete' in have and have & {'ns', 'namespace', 'namespaces'}:
            return 'kubectl delete namespace'
        if 'aws' in have and 's3' in have and ('rb' in have or 'rm' in have):
            return 'aws s3 rb/rm'
        if 'supabase' in have and 'db' in have and 'reset' in have:
            return 'supabase db reset'
        if 'prisma' in have and 'migrate' in have and 'reset' in have:
            return 'prisma migrate reset'
        if any(w.startswith(('db:drop', 'db:reset', 'db:purge')) for w in words):
            return 'a database drop task'
        if 'diskutil' in have and any(w.lower().startswith(('erase', 'partition', 'zero', 'secureerase')) for w in words):
            return 'diskutil erase'
        if 'dd' in have and any(w.startswith('of=/dev/') for w in words):
            return 'dd onto a device'
    return None


def strip_prefix(cmd):
    """Drop VAR=value assignments and wrappers such as sudo in front of the real command."""
    i = 0
    while i < len(cmd):
        t = cmd[i]
        if re.match(r'^[A-Za-z_][A-Za-z0-9_]*=', t) or t in KEYWORDS:
            i += 1
        elif os.path.basename(t) in WRAPPERS:
            i += 1
            while i < len(cmd) and cmd[i].startswith('-'):
                i += 1
        else:
            break
    return cmd[i:]


def git_dirty(folder):
    """True when the git work tree at folder has changes. None when it is not a repo or unknown."""
    try:
        r = subprocess.run(['git', '-C', folder, 'status', '--porcelain'],
                           capture_output=True, text=True, timeout=6)
        if r.returncode != 0:
            return None
        return bool(r.stdout.strip())
    except Exception:
        return None


def follow_cd(cmd, cur):
    """The folder a command sequence is in after this command. None = the guard cannot tell."""
    c = strip_prefix(cmd)
    if not c or os.path.basename(c[0]) not in ('cd', 'pushd'):
        return cur
    targets = [a for a in c[1:] if not a.startswith('-') or a == '-']
    if not targets:
        return HOME
    t = re.sub(r'\$\{?HOME\}?', HOME, targets[0])
    if t == '-' or '$' in t or '`' in t or '*' in t or re.match(r'^[+-]\d+$', t):
        return None
    bare = not t.startswith(('/', './', '../', '~')) and t not in ('.', '..')
    if bare and (os.environ.get('CDPATH') or ROOT.get('cdpath')):
        return None         # with CDPATH set, a bare name may lead somewhere else
    if not os.path.isabs(t) and not t.startswith('~') and \
            (cur is None or not os.path.isdir(os.path.join(cur, t))):
        return None         # no such folder here: the cd fails, or leads elsewhere
    if t == '~' or t.startswith('~/'):
        t = HOME + t[1:]
    if os.path.isabs(t):
        return real(t)
    return real(os.path.join(cur, t)) if cur else None


def check_rm(args, cwd, whole):
    flags = [a for a in args if a.startswith('-') and a != '--']
    recursive = any(a in ('--recursive',) or (not a.startswith('--') and re.search(r'[rR]', a)) for a in flags)
    if not recursive:
        return
    targets = [a for a in args if not a.startswith('-')]
    cwd_real = real(ROOT['path'] or cwd or HOME)     # the project folder, not the current one
    for raw in targets:
        t = raw
        if re.search(r'\$\{?HOME\}?', t):
            t = re.sub(r'\$\{?HOME\}?', HOME, t)
        if '$' in t or '`' in t:
            names = re.findall(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?', t)
            from_mktemp = bool(names) and '`' not in t and re.match(r'^\$\{?[A-Za-z_]', t) and all(
                re.search(r'(^|[\s;&|(])' + re.escape(v) + r'=["\']?(\$\(\s*mktemp\b|`\s*mktemp\b)', whole)
                for v in names)
            if from_mktemp:
                continue
            raise Block(f"rm -r on '{raw}': the target holds a variable the guard cannot resolve. "
                        "If it is empty, this deletes from the root.",
                        "Print the variable first, then delete the exact path.")
        if t == '~' or t.startswith('~/'):
            t = HOME + t[1:]
        star = t in ('*', '.*', './*', './.*') or t.endswith('/*') or t.endswith('/.*')
        base = t[:-1].rstrip('/') if star else t.rstrip('/')
        if star and base in ('', '.'):
            base = '.'
        if cwd is None and not os.path.isabs(base):
            raise Block(f"rm -r on '{raw}' after a cd the guard cannot follow. It cannot tell which folder this deletes.",
                        "Use the full path of the folder you mean.")
        path = real(base if os.path.isabs(base) else os.path.join(cwd, base or '/'))
        if raw.startswith('/') and base == '':
            path = '/'
        label = None
        if path == '/':
            label = 'the root folder'
        elif path == real(HOME):
            label = 'your home folder'
        elif os.path.dirname(path) in ('/', real(HOME)) and not is_temp(path):
            label = f"a top-level folder ({path})"
        elif inside(cwd_real, path):
            label = 'the whole project folder' if path == cwd_real else f"a parent of the project ({path})"
        elif os.path.basename(path) == '.git':
            label = 'the git history (.git)'
        elif not inside(path, cwd_real) and not is_temp(path):
            label = f"a folder outside this project ({path})"
        if label:
            raise Block(f"rm -r would delete {label}.",
                        "Delete the exact sub-folder you mean, or move it to the Trash instead.")


def check_find(args, cwd):
    cwd = cwd or ROOT['path'] or HOME
    if '-delete' not in args and not ('-exec' in args and 'rm' in args):
        return
    roots = []
    for a in args:
        if a.startswith('-') or a in ('(', '!'):
            break
        roots.append(a)
    roots = roots or ['.']
    filtered = any(a in ('-name', '-iname', '-path', '-ipath', '-regex', '-mtime', '-mmin', '-newer', '-size', '-empty')
                   for a in args)
    for r in roots:
        t = HOME + r[1:] if (r == '~' or r.startswith('~/')) else re.sub(r'\$\{?HOME\}?', HOME, r)
        path = real(t if os.path.isabs(t) else os.path.join(cwd, t))
        broad = path in ('/', real(HOME)) or os.path.dirname(path) == '/'
        if broad or not filtered:
            raise Block(f"find with a delete on '{r}'" + ('' if filtered else ' and no filter') + '.',
                        "Run it without the delete first and read the list.")


def check_git(args, cwd):
    cwd = cwd or ROOT['path'] or HOME
    folder = cwd
    i = 0
    while i < len(args) and args[i].startswith('-'):
        if args[i] == '-C' and i + 1 < len(args):
            folder = args[i + 1] if os.path.isabs(args[i + 1]) else os.path.join(cwd, args[i + 1])
            i += 2
        elif args[i] in ('-c', '--git-dir', '--work-tree') and i + 1 < len(args):
            i += 2
        else:
            i += 1
    rest = args[i:]
    if not rest:
        return
    sub, opts = rest[0], rest[1:]

    def lose_if_dirty(what):
        if git_dirty(folder):
            raise Block(f"{what} would throw away changes that are not committed.",
                        "Run `git stash` first (it keeps the changes), or commit them.")

    if sub == 'reset' and '--hard' in opts:
        lose_if_dirty('git reset --hard')
    elif sub == 'checkout':
        if any(o in ('-f', '--force') for o in opts):
            lose_if_dirty('git checkout --force')
        paths = opts[opts.index('--') + 1:] if '--' in opts else [o for o in opts if not o.startswith('-')]
        if any(p in ('.', './', ':/', '*') for p in paths):
            lose_if_dirty('git checkout .')
    elif sub == 'restore':
        index_only = ('--staged' in opts or '-S' in opts) and '--worktree' not in opts and '-W' not in opts
        if any(o in ('.', './', ':/', '*') for o in opts) and not index_only:
            lose_if_dirty('git restore .')
    elif sub == 'clean':
        shorts = ''.join(o[1:] for o in opts if o.startswith('-') and not o.startswith('--'))
        if ('f' in shorts or '--force' in opts) and 'n' not in shorts and '--dry-run' not in opts:
            raise Block("git clean -f deletes files git does not track. They cannot be brought back.",
                        "Run `git clean -nd` first to see the list.")
    elif sub == 'stash' and opts and opts[0] in ('drop', 'clear'):
        raise Block(f"git stash {opts[0]} deletes saved work.",
                    "Run `git stash list` and `git stash show -p` first.")
    elif sub == 'push':
        forced = any(o in ('-f', '--force') or (o.startswith('-') and not o.startswith('--') and 'f' in o[1:])
                     for o in opts)
        plus = any(o.startswith('+') and len(o) > 1 for o in opts if not o.startswith('-'))
        if forced or plus:
            raise Block("A forced push overwrites the history on the remote.",
                        "Use `git push --force-with-lease`, which refuses when someone else pushed.")


def check_sql(text, tool):
    if SQL_DESTROY.search(text):
        raise Block(f"{tool} is asked to drop or truncate.", "Take a backup first, and let the user run it.")
    for m in SQL_DELETE.finditer(text):
        if not re.search(r'\bwhere\b', m.group(0), re.I):
            raise Block(f"{tool} is asked to DELETE FROM a table with no WHERE: every row goes.",
                        "Add a WHERE clause, or take a backup first.")


def check_simple(cmd, cwd, whole, depth, blind=False):
    cmd = strip_prefix(cmd)
    if not cmd:
        return
    name, args = os.path.basename(cmd[0]), cmd[1:]
    joined = ' '.join(cmd)

    if name in LAUNCHERS:
        # The command a launcher starts sits somewhere among its arguments. Each position is
        # tried as the start of a command, so no list of names has to be complete.
        for k, word in enumerate(args):
            if word.startswith('-'):
                continue
            spend(word)     # launchers inside launchers: the shared budget keeps this bounded
            if name in ('xargs', 'gxargs', 'parallel') and os.path.basename(word) == 'rm':
                flags = [a for a in args[k + 1:] if a.startswith('-')]
                if any(a == '--recursive' or (not a.startswith('--') and re.search(r'[rR]', a)) for a in flags):
                    raise Block(f"{name} feeds rm -r with paths from a pipe. The guard cannot see what would be deleted.",
                                "Print the list first, then delete the exact paths.")
            check_simple(args[k:], cwd, whole, depth, blind)
        return
    if name in SHELLS and '-c' in args:
        k = args.index('-c')
        if k + 1 < len(args):
            if blind:
                check_simple(args[k + 1:], cwd, whole, depth, blind=True)
            else:
                scan(args[k + 1], cwd, depth + 1)
        return
    if name == 'eval' and args:
        if blind:
            check_simple(args, cwd, whole, depth, blind=True)
        else:
            scan(' '.join(args), cwd, depth + 1)
        return
    if name in ('npx', 'bunx', 'pnpm', 'yarn', 'bundle', 'uv', 'poetry') and args:
        rest = [a for a in args if a not in ('exec', 'run', 'dlx', '-y', '--yes')]
        if rest:
            check_simple(rest, cwd, whole, depth, blind)
        return

    folders = [cwd] + [f for f in ALSO_IN['folders'] if f != cwd]
    if name == 'rm':
        for f in folders:
            check_rm(args, f, whole)
    elif name == 'find':
        for f in folders:
            check_find(args, f)
    elif name == 'git':
        for f in folders:
            check_git(args, f)
    elif name in DB_CLIENTS:
        check_sql(joined, name)
    elif name == 'dropdb':
        raise Block("dropdb deletes a database.", "Take a backup first, and let the user run it.")
    elif name == 'supabase' and args[:2] == ['db', 'reset']:
        raise Block("supabase db reset wipes the database.", "Let the user run it.")
    elif name == 'prisma' and args[:2] == ['migrate', 'reset']:
        raise Block("prisma migrate reset wipes the database.", "Use `prisma migrate dev`, or let the user run it.")
    elif name in ('rails', 'rake') and any(re.match(r'^db:(drop|reset|purge)', a) for a in args):
        raise Block("This Rails task drops the database.", "Let the user run it.")
    elif name in ('terraform', 'tofu') and (args[:1] == ['destroy'] or (args[:1] == ['apply'] and '-destroy' in args)):
        raise Block("terraform destroy removes the whole setup, data included.",
                    "Run `terraform plan -destroy` and show the user the list.")
    elif (name == 'docker-compose' or (name == 'docker' and args[:1] == ['compose'])) and 'down' in args \
            and any(a in ('-v', '--volumes') or (a.startswith('-') and not a.startswith('--') and 'v' in a) for a in args):
        raise Block("compose down with -v removes the volumes, and the data in them.",
                    "Run `docker compose down` without -v.")
    elif name == 'docker' and ((args[:2] == ['volume', 'prune']) or (args[:2] == ['volume', 'rm'])
                               or (args[:2] == ['system', 'prune'] and '--volumes' in args)):
        raise Block("This removes docker volumes, and the data in them.", "List them with `docker volume ls` first.")
    elif name == 'kubectl' and args[:1] == ['delete'] and len(args) > 1 and args[1] in ('namespace', 'namespaces', 'ns'):
        raise Block("Deleting a namespace removes everything in it.", "Let the user run it.")
    elif name == 'aws' and args[:2] == ['s3', 'rb']:
        raise Block("aws s3 rb removes a bucket.", "Let the user run it.")
    elif name == 'aws' and args[:2] == ['s3', 'rm'] and '--recursive' in args:
        raise Block("aws s3 rm --recursive empties a bucket or prefix.", "Add --dryrun first and read the list.")
    elif name.startswith('mkfs'):
        raise Block("mkfs formats a disk.", "Let the user run it.")
    elif name == 'dd' and any(a.startswith('of=/dev/') for a in args):
        raise Block("dd would write over a device.", "Let the user run it.")
    elif name == 'diskutil' and args[:1] and args[0].lower().startswith(('erase', 'partition', 'zero', 'secureerase')):
        raise Block("diskutil would erase a disk.", "Let the user run it.")


def scan(text, cwd, depth=0):
    if depth > 4 or not text.strip():
        return
    spend(text)
    if depth == 0:
        blind_check(text, cwd)      # the whole text, here-documents included, quotes ignored
        # A $'...' string is also read written out. Both spellings are checked, so writing it
        # out can only add a stop: if the guard is wrong about where such a string is, the
        # original text has still been read as it stands.
        expanded = expand_dollar_quotes(text)
        if expanded != text:
            blind_check(expanded, cwd)
            scan(expanded, cwd, depth + 1)
    text, bodies = normalize(text)
    for kinds, body, quoted in bodies:
        # Only a body that is fed to a shell is read as commands.
        if 'commands' in kinds:
            scan(body, cwd, depth + 1)
        # In an unquoted here-document the shell still runs $( ) and backticks, whatever the
        # body is fed to. They are taken from the raw body: a '#' or a '<<' in there means
        # nothing to the shell, so the command-line rules must not be applied to it.
        if not quoted:
            for inner in substitutions(body):
                scan(inner, cwd, depth + 1)
        for kind in kinds:
            if kind.startswith('sql:'):
                check_sql(body, kind[4:])
            elif kind.startswith('code:') or kind == 'commands':
                # 'commands' gets the program check too: a launcher the guard does not know
                # may be running an interpreter.
                m = CODE_DESTROY.search(body)
                m = m.group(0).strip()[:40] if m else (rough(body) if kind != 'commands' else None)
                if m:
                    what = kind[5:] if kind.startswith('code:') else 'a'
                    raise Block(f"a program in a here-document ({what}) contains `{m}`.",
                                "Put the program in a file the user can read, or let the user run it.")
    try:
        tokens = tokenize(text)
    except ValueError:
        # Unbalanced quotes: the guard cannot split this into commands. Do not wave it through
        # when it holds one of the destructive words.
        m = rough(text)
        if m:
            raise Block(f"the guard could not read this command fully, and it contains `{m}`.",
                        "Fix the quoting, or run the destructive part as its own command.")
        tokens = []
    where = Folders(cwd)
    for cmd, joiner in split_commands(tokens):
        if cmd:
            now = where.before_command()
            ALSO_IN['folders'] = now[1:]
            check_simple(cmd, now[0], text, depth)
        where.after_command(cmd, joiner)
    ALSO_IN['folders'] = []
    # command substitutions on the command line are commands too
    for inner in substitutions(text):
        scan(inner, cwd, depth + 1)


def deadline(seconds):
    """Raise TooComplex after this many seconds (0 = switch the timer off). Where the system
    has no such timer the work budget alone applies."""
    try:
        import signal

        def out_of_time(signum, frame):
            raise TooComplex()
        signal.signal(signal.SIGALRM, out_of_time)
        signal.setitimer(signal.ITIMER_REAL, seconds)
    except Exception:
        pass


def log(reason):
    try:
        os.makedirs(os.path.dirname(EVENT_LOG), exist_ok=True)
        with open(EVENT_LOG, 'a') as fh:
            fh.write(json.dumps({'ts': int(time.time()), 'hook': 'destroy-guard', 'event': 'block',
                                 'detail': reason}) + '\n')
    except Exception:
        pass


def main():
    if os.path.exists(KILL_SWITCH) or os.environ.get('GMOS_ADMIN_OVERRIDE') == '1':
        return 0
    setting = os.environ.get('GMOS_DESTROY_GUARD')
    if setting == '0':
        return 0
    if setting != '1' and not os.path.exists(os.path.join(GMOS_HOME, 'destroy-guard-on')):
        return 0
    data = json.load(sys.stdin)
    if data.get('tool_name') != 'Bash':
        return 0
    command = (data.get('tool_input') or {}).get('command') or ''
    cwd = data.get('cwd') or os.getcwd()
    ROOT['path'] = cwd
    ROOT['cdpath'] = 'CDPATH' in command
    try:
        try:
            deadline(MAX_SECONDS)
            scan(command, cwd)
            deadline(0)
        except Block:
            deadline(0)
            raise
        except Exception as e:
            # Out of budget or out of time, or an error inside the guard. Do not let the
            # command through unseen when it holds a destructive word.
            deadline(0)
            m = rough(command)
            if not m:
                c = CODE_DESTROY.search(command)
                m = c.group(0).strip()[:40] if c else None
            if m:
                why = ('is too long or too nested for the guard to check in full'
                       if isinstance(e, TooComplex) else 'could not be checked')
                raise Block(f"this command {why}, and it contains `{m}`.",
                            "Run the destructive part as its own plain command, or let the user run it.")
    except Block as b:
        log(b.what)
        sys.stderr.write(
            f"DESTROY GUARD BLOCK: {b.what}\n\n"
            "This command can destroy work or data that cannot be brought back.\n"
            f"Safer way: {b.safer}\n"
            "It is a safety gate, not a missing capability. To proceed:\n"
            "  1. Tell the user exactly what would be removed and why you want to.\n"
            "  2. If they agree, THEY run it: typing `! <command>` in Claude Code runs it in their own shell.\n"
            "  The user can switch this guard off: rm ~/.god-mode-os/destroy-guard-on\n")
        return 2
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception:
        sys.exit(0)
