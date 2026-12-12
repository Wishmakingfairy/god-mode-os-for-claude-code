#!/usr/bin/env python3
# destroy-guard.py : PreToolUse hook on Bash.
# Stops the shell commands that cause the losses people report most with coding agents:
# a recursive delete of the home folder or the whole project, a hard git reset over unsaved
# work, a dropped database, a destroyed cloud setup.
#
# It only fires when there is something to lose:
#   - rm -r on the root, the home folder, a folder directly under it, the project folder or its
#     parents, .git, another repository, a path outside the project, a source folder with
#     uncommitted changes, or a target it cannot resolve. The project is the git work tree the
#     session runs in. Variables set on the same line and for-loops are followed, and so is cd.
#   - git reset --hard, checkout . , restore . , checkout or restore of a whole folder,
#     checkout -f, switch -f: only when the work tree has uncommitted changes, and not after a
#     git stash or a full commit earlier on the same line. One file passes.
#   - git clean -f, git stash drop/clear, git push --force (--force-with-lease passes)
#   - DROP DATABASE/TABLE/SCHEMA, TRUNCATE, DELETE without WHERE through a database client,
#     also piped in or started through docker exec; framework resets (prisma, artisan, Django)
#   - terraform/pulumi/cdk destroy, docker volumes, compose down -v, kubectl delete namespace,
#     aws s3 rb / rm --recursive, gh repo delete, mkfs, dd onto a device
# Deleting a build folder, a cache, a temp folder or single files passes.
# Not covered: what a script does (npm run clean, make clean), and overwriting (> file, mv, cp,
# rsync --delete).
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

# Folders under home that only hold things a tool can fetch or build again.
CACHE_ROOTS = ('~/.cache', '~/Library/Caches', '~/Library/Developer/Xcode/DerivedData', '~/.npm',
               '~/.gradle/caches', '~/.pnpm-store')
# File and folder names that only hold what a tool can build or fetch again. A find that
# selects by one of these may delete, also in a tree with uncommitted changes.
REBUILDABLE = {'__pycache__', '*.pyc', '*.pyo', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.tox',
               'node_modules', '*.egg-info', '.DS_Store', '*.o', '*.class', '*.tmp', '*.log', '.cache',
               '.turbo', '.next', '.nuxt', '.parcel-cache', 'coverage', '.coverage', '.nyc_output',
               'dist', 'build', 'target', '.gradle', '*.orig', '*.rej', 'Thumbs.db', '*.map',
               '*.tsbuildinfo', '.eslintcache', '.sass-cache', '*.swp'}
# Names from the list above that are usually build output but are sometimes source (a folder
# tools/build, a game's level1.map). A find by one of these passes only when everything under
# that name is either saved in git or ignored by it.
SOMETIMES_SOURCE = {'dist', 'build', 'target', 'coverage', '*.map', '*.log', '*.tmp', '.cache'}
# What happened earlier in the same command line: `git stash && git reset --hard` loses nothing.
CHAIN = {'saved': None, 'added': None}
TEMP_ROOTS = ('/tmp', '/private/tmp', '/var/tmp', '/private/var/tmp', '/var/folders', '/private/var/folders')
WRAPPERS = {'sudo', 'command', 'time', 'nohup', 'nice', 'env', 'exec', 'builtin', 'doas'}
# Words of the shell language that stand in front of a command: `then rm ...`, `do git ...`.
KEYWORDS = {'if', 'then', 'else', 'elif', 'while', 'until', 'do', '!', '{', '(', 'coproc'}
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
    return any(path != r and inside(path, r) for r in TEMP_ROOTS) and not inside(path, real(HOME))


# An escaped bracket or semicolon ( \( \) \; ) is an ordinary character for the shell, the way
# find wants them. The tokenizer would hand them back looking like operators, so they travel
# through it as stand-ins and are put back once the line is split into commands.
_ESCAPED = {'(': '\ue001', ')': '\ue002', ';': '\ue003'}
_UNESCAPE = str.maketrans({v: k for k, v in _ESCAPED.items()})


def mark_escapes(text):
    if any(c in text for c in _ESCAPED.values()):
        # typed into the command, a stand-in would be read as a bracket or a semicolon
        raise Block("the command holds characters the guard uses for its own bookkeeping "
                    "(U+E001 to U+E003).", "Remove them from the command.")
    out, i, n, quote = [], 0, len(text), ''
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == '\\' and quote == '"' and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = ''
        elif ch in ('"', "'"):
            quote = ch
            out.append(ch)
        elif ch == '\\' and i + 1 < n:
            nxt = text[i + 1]
            out.append(_ESCAPED.get(nxt, ch + nxt))
            i += 1
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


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
            cur.append(t.translate(_UNESCAPE))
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
        self.made = set()       # folders created on this command line (mkdir -p x && cd x)
        self.vars = {}          # shell variables this command line sets (see note_variables)
        self.before = None      # the command just before, and how it is joined to the next
        self.pending = None     # NAME=$( was seen; waiting for the command inside
        self.closing = None     # NAME=$(mktemp ...) was seen; waiting for what follows the bracket

    def feeder(self):
        """The command whose output is piped into the one about to run, or None."""
        return self.before if self.last in ('|', '|&') else None

    def before_command(self):
        if not self.chained:
            CHAIN['saved'] = CHAIN['added'] = None      # a stash or commit before this may have failed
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
        if self.closing:
            name, was_sure = self.closing
            self.closing = None
            if not cmd and core and was_sure:           # the bracket was followed by an operator
                self.vars[name] = [TEMP_MARK]
        if cmd:
            moved = []
            core_after = ''.join(c for c in joiner if c not in '(){} \t')
            sure = (not self.chained and self.last not in ('|', '|&', '||') and not self.saved
                    and core_after not in ('|', '|&', '&'))
            m = re.match(r'^([A-Za-z_][A-Za-z0-9_]*)=\$$', cmd[0]) if len(cmd) == 1 else None
            if m and joiner.strip().startswith('('):
                self.pending = (m.group(1), sure)           # NAME=$(  ... the next command decides
                self.vars[m.group(1)] = None
            elif self.pending and os.path.basename(cmd[0]) == 'mktemp' and joiner.strip().startswith(')') \
                    and all(re.match(r'^[-\w./=]+$', w) for w in cmd[1:]):
                # NAME=$(mktemp -d) counts only when the bracket ends the command: an operator
                # must follow it. Text attached after the bracket (NAME=$(mktemp -d)/../..) or
                # another command word (NAME=$(mktemp -d) rm ...) makes the value unknown.
                name, was_sure = self.pending
                self.pending = None
                if core_after:
                    self.vars[name] = [TEMP_MARK] if was_sure else None
                else:
                    self.vars[name] = None
                    self.closing = (name, was_sure)     # decided by what comes next
            else:
                self.pending = None
                note_variables(cmd, self.vars, sure)
            self.before = cmd
            c = strip_prefix(cmd)
            if c and os.path.basename(c[0]) == 'mkdir':
                for f in self.now:
                    for w in c[1:]:
                        if f and not w.startswith('-') and '$' not in w:
                            self.made.add(real(w if os.path.isabs(w) else os.path.join(f, w)))
            for f in self.now:
                g = follow_cd(cmd, f, self.made)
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
    lex = shlex.shlex(mark_escapes(text), posix=True, punctuation_chars=';&|()')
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


def unclear_quoting(text):
    """True when the text uses quoting this guard does not trust itself to read: a $'...' or
    $"..." string, a quote inside ${ }, or a case statement (its patterns close brackets that
    were never opened). Plain single and double quotes are read the way the shell reads them."""
    if "$'" in text or '$"' in text or re.search(r'\besac\b', text):
        return True
    i = text.find('${')
    while i != -1:
        j = text.find('}', i)
        if j == -1 or "'" in text[i:j] or '"' in text[i:j]:
            return True
        i = text.find('${', j)
    return False


def substitutions(text, trust_quotes=False):
    """The commands inside $( ) and backticks.

    trust_quotes=True (a command line with plain quoting): read the way the shell does. Text
    in single quotes is not expanded, so nothing is taken from it. Only the outermost
    substitutions are returned; scan() reads each one as a command line of its own and finds
    what is inside, here-documents included.

    trust_quotes=False (a here-document body, or quoting the guard does not trust): quotes
    are not used to skip anything. Every $( and every backtick counts, and each $( is closed
    in two ways, with and without quotes in mind. Reading too much costs a false stop;
    reading too little would let a delete through."""
    found, seen, n = [], set(), len(text)

    def add(inner):
        if inner.strip() and inner not in seen:
            seen.add(inner)
            found.append(inner)
            if len(found) > MAX_SUBSTITUTIONS:
                raise TooComplex()

    def close(i, quote_aware):
        """The index just past the bracket that closes the $( at i."""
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
        return j, depth == 0

    if trust_quotes:
        i, dq = 0, False
        while i < n:
            c = text[i]
            if c == '\\':
                i += 2
            elif c == '"':
                dq = not dq
                i += 1
            elif c == "'" and not dq:
                j = text.find("'", i + 1)
                i = n if j == -1 else j + 1
            elif text.startswith('$(', i) and not text.startswith('$((', i):
                j, closed = close(i, True)
                add(text[i + 2:j - 1] if closed else text[i + 2:])
                i = j
            elif c == '`':
                j = i + 1
                while j < n and text[j] != '`':
                    j += 2 if text[j] == '\\' else 1
                add(text[i + 1:j])
                i = j + 1
            else:
                i += 1
        return found

    starts = 0
    i = text.find('$(')
    while i != -1:
        if not text.startswith('$((', i):
            starts += 1
            if starts > MAX_SUBSTITUTIONS:
                raise TooComplex()
            for quote_aware in (True, False):
                j, closed = close(i, quote_aware)
                add(text[i + 2:j - 1] if closed else text[i + 2:])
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
    """A second reading, used when the quoting is of a kind this guard does not trust itself
    to read (see unclear_quoting): as if no quote and no backslash were there. The text is cut
    at every control character and line break, and each piece is checked with the full rules.

    The price in such a command: a line or a bracketed piece that starts with a destructive
    command is stopped even when it is only text. A sentence that mentions one passes, because
    a piece is checked by its first word. Commands with plain single and double quotes are
    not read this way: there the quotes are trusted, so a commit message, a search pattern or
    a file written with a quoted here-document can name any command."""
    CHAIN['saved'] = CHAIN['added'] = None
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
            ALSO_IN['vars'] = where.vars
            ALSO_IN['piped_from'] = where.feeder()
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
    r'|\b(?:rm|rmdir)\w{0,8}\s*\([^)]{0,300}recursive\s*:\s*true|\brm_rf\b|\brm_r\b|\bremove_tree\b'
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
            if phrase in low and not (phrase == 'delete from' and ' where ' in low + ' '):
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


# The guard runs git inside whatever repository the command names. A repository can carry
# settings that make git start a program (a file-system monitor, hooks). These options switch
# that off, so that asking "is the tree dirty?" never runs anything from the repository.
# A repository that names a content filter is not asked at all: see names_own_filter().
SAFE_GIT = ['git', '-c', 'core.fsmonitor=', '-c', 'core.hooksPath=/dev/null', '-c', 'core.untrackedCache=false',
            '--no-optional-locks']


# GIT_NO_LAZY_FETCH: in a partial clone a missing object makes git fetch, and a fetch can
# start a program the repository names (remote.*.uploadpack, an ext:: address)
GIT_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', GIT_NO_LAZY_FETCH='1')
_OWN_FILTERS = {}


def names_own_filter(folder):
    """True when the repository itself (not the user's own git settings) names a content
    filter, or when the guard cannot find out. A filter is a program git starts to compare
    file content, for example during `git status`. The guard must never start a program that
    a repository chose, and it does not try to switch filters off by name: names come from
    the repository too. So for such a repository it does not ask git about changes at all,
    and treats the tree as one that may hold uncommitted work.
    The same holds for a repository set up as a partial clone: there a question to git can
    turn into a fetch, and a fetch can start a program the repository names. (Older versions
    of git do not know the switch that forbids the fetch, so the guard does not rely on it.)
    Reading the settings starts nothing. A filter in the user's own settings (git-lfs puts
    one there) is the user's choice and is left alone."""
    if folder not in _OWN_FILTERS:
        own = True
        try:
            r = subprocess.run(SAFE_GIT + ['-C', folder, 'config', '--show-scope', '--includes',
                                           '--get-regexp',
                                           r'^(filter\.|extensions\.partialclone$|remote\..*\.promisor$)'],
                               capture_output=True, text=True, timeout=3, env=GIT_ENV)
            # exit 1 with no output: no filter anywhere. exit 0: one line per setting, scope first
            if r.returncode in (0, 1) and not r.stderr.strip():
                scopes = {line.split(None, 1)[0] for line in r.stdout.splitlines() if line.strip()}
                own = bool(scopes - {'global', 'system'})
        except (subprocess.SubprocessError, OSError):
            own = True
        _OWN_FILTERS[folder] = own
    return _OWN_FILTERS[folder]


def git_out(folder, *args):
    """Run git in folder. Returns (state, output): state is 'ok', 'norepo' or 'unknown'."""
    try:
        r = subprocess.run(SAFE_GIT + ['-C', folder] + list(args), capture_output=True, text=True,
                           timeout=3, env=GIT_ENV)
    except (subprocess.SubprocessError, OSError):
        return 'unknown', ''        # the guard's own time limit is not caught here on purpose
    if r.returncode == 0:
        return 'ok', r.stdout
    if 'not a git repository' in (r.stderr or '').lower():
        return 'norepo', ''
    return 'unknown', ''


def git_dirty(folder, paths=None, tracked_only=False, submodules=True):
    """True when the work tree (or these paths in it) holds changes that would be lost.
    No repository: False, there is nothing git could lose. When git cannot answer (it fails,
    or takes too long), True: the guard cannot tell, so it does not open the gate.
    submodules: each submodule inside the paths is asked in the same careful way, as a
    repository of its own. A plain reset leaves submodule content alone, but a reset with
    --recurse-submodules or one run through `git submodule foreach` does not, and the guard
    does not try to tell these apart."""
    state, _ = git_out(folder, 'rev-parse', '--git-dir')       # reads no file content
    if state == 'norepo':
        return False
    if state == 'unknown' or names_own_filter(folder):
        return True
    # status leaves submodules out: looking into one from here would run git with that
    # repository's settings. Each one is asked separately, below
    args = ['status', '--porcelain', '--ignore-submodules=all']
    if paths:
        if all(q.startswith(':(') for q in paths):
            args.append('--untracked-files=all')    # a name pattern must see into new folders
        args += ['--'] + list(paths)
    state, out = git_out(folder, *args)
    if state == 'norepo':
        return False
    if state == 'unknown':
        return True
    lines = [l for l in out.splitlines() if l.strip()]
    if tracked_only:
        lines = [l for l in lines if not l.startswith('??')]
    if lines or not submodules:
        return bool(lines)
    # a name pattern (":(top,glob)**/build") is a question for every submodule; a plain path
    # only for the submodules under it
    by_name = bool(paths) and all(q.startswith(':(') for q in paths)
    state, out = git_out(folder, 'ls-files', '-s', '-z',
                         *((['--'] + list(paths)) if paths and not by_name else []))
    if state != 'ok':
        return True                                 # reads the index only; no answer: do not open the gate
    for entry in out.split('\0'):
        head, _, name = entry.partition('\t')
        if not head.startswith('160000 ') or not name:
            continue                                # 160000 is a submodule entry
        sub = os.path.join(folder, name)
        if os.path.exists(os.path.join(sub, '.git')) \
                and git_dirty(sub, paths if by_name else None, tracked_only, True):
            return True
    return False


def project_root():
    """The project: the git work tree the session runs in, else the session's folder."""
    if ROOT.get('root') is None:
        cwd = ROOT['path'] or HOME
        state, out = git_out(cwd, 'rev-parse', '--show-toplevel')
        ROOT['root'] = real(out.strip()) if state == 'ok' and out.strip() else real(cwd)
    return ROOT['root']


def is_cache(path):
    for c in CACHE_ROOTS:
        root = real(HOME + c[1:])
        if path != root and inside(path, root):
            return True
    return False


def follow_cd(cmd, cur, made=()):
    """The folder a command sequence is in after this command. None = the guard cannot tell.
    made: folders created earlier on the same command line (mkdir -p x && cd x)."""
    c = strip_prefix(cmd)
    if not c or os.path.basename(c[0]) not in ('cd', 'pushd'):
        return cur
    targets = [a for a in c[1:] if not a.startswith('-') or a == '-']
    if not targets:
        return HOME
    t = re.sub(r'\$\{?HOME\}?', HOME, targets[0])
    if re.match(r'^' + MKTEMP_CALL + r'$', t):
        return real('/tmp/gmos-mktemp')         # cd "$(mktemp -d)": a fresh temp folder
    m = re.match(r'^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$', t)
    if m:
        values = variable_values(m.group(1), ROOT.get('whole') or '', cur)
        if values and len(values) == 1:
            t = values[0]                       # also cd "$T" where T came from mktemp
    if t == '-' or '$' in t or '`' in t or '*' in t or re.match(r'^[+-]\d+$', t):
        return None
    t = tilde(t)
    if t is None:
        return None
    bare = not t.startswith(('/', './', '../', '~')) and t not in ('.', '..')
    if bare and (os.environ.get('CDPATH') or ROOT.get('cdpath')):
        return None         # with CDPATH set, a bare name may lead somewhere else
    if os.path.isabs(t):
        return real(t)
    if cur is None:
        return None
    dest = real(os.path.join(cur, t))
    if not os.path.isdir(dest) and dest not in made:
        return None         # no such folder here: the cd fails, or leads elsewhere
    return dest


MKTEMP_CALL = r'\$\(\s*mktemp(?:\s+[-\w./=]+)*\s*\)'


def from_mktemp(name, whole):
    """True when the line assigns this variable straight from mktemp."""
    return bool(re.search(r'(?:^|[\s;&|(])' + re.escape(name) + r'=["\']?(?:' + MKTEMP_CALL + r'|`\s*mktemp\b[^`]*`)["\']?(?:\s|;|&|$)', whole))


def variable_values(name, whole, cwd):
    """The values a shell variable can have at this point, as far as the command line itself
    says. Known only when:
      - an earlier command on the line is a plain assignment of a literal (OUT=dist), or a for
        loop over literal words (for d in a b c). These are read from the split commands, not
        from the raw text, so text inside quotes never counts as an assignment
      - or it is one of a few well-known names that the line does not touch.
    Anything else (+=, read, unset, export with an expansion, no assignment at all) is
    unknown, and an unknown variable in a recursive delete is stopped."""
    table = ALSO_IN.get('vars') or {}
    if name in table:
        values = table[name]
        if not values or len(values) > 20 or any(v == '' for v in values):
            return None
        return list(values)
    if re.search(r'\b' + re.escape(name) + r'\+?=', whole):
        return None         # set somewhere on the line in a way the guard did not follow
    if name == 'HOME':
        return [HOME]
    if name == 'PWD':
        return [cwd] if cwd else None
    if name == 'CLAUDE_PROJECT_DIR':
        return [project_root()]
    if name == 'TMPDIR':
        return ['/tmp/gmos-tmpdir']
    return None


TEMP_MARK = '/tmp/gmos-mktemp'      # stands for "a fresh folder made by mktemp"


def note_variables(cmd, table, sure=True):
    """Keep track of what a command does to shell variables.
    table: name -> list of literal values, or None for 'the guard cannot tell'.
    sure: the command runs for certain and in the shell itself (it is not behind && or ||, not
    in a pipe, not inside brackets). An assignment that is not sure makes the value unknown."""
    if not cmd:
        return
    ident = r'[A-Za-z_][A-Za-z0-9_]*'
    assign = re.compile(r'^(' + ident + r')(\+?)=(.*)$', re.S)

    def value(m):
        v = m.group(3)
        if m.group(2):
            return None                                     # NAME+=...
        if re.match(r'^' + MKTEMP_CALL + r'$', v):
            return [TEMP_MARK]                              # NAME="$(mktemp -d)"
        return [v] if ('$' not in v and '`' not in v) else None

    words = list(cmd)
    conditional = False
    while words and words[0] in KEYWORDS:                   # then OUT=x, do OUT=x, ! OUT=x
        words = words[1:]
        conditional = True
    if not words:
        return
    if all(assign.match(w) for w in words):
        for w in words:
            m = assign.match(w)
            table[m.group(1)] = value(m) if (sure and not conditional) else None
        return
    head = words[0]
    if head == 'for' and len(words) >= 3 and words[2] == 'in' and re.match(r'^' + ident + r'$', words[1]):
        items = words[3:]
        ok = sure and items and all('$' not in w and '`' not in w and '*' not in w for w in items)
        table[words[1]] = items if ok else None
        return
    if head in ('export', 'declare', 'typeset', 'local', 'readonly'):
        for w in words[1:]:
            m = assign.match(w)
            if m:
                table[m.group(1)] = value(m) if (sure and not conditional) else None
        return
    if head in ('read', 'unset', 'mapfile', 'readarray', 'getopts', 'printf', 'select'):
        for w in words[1:]:
            if re.match(r'^' + ident + r'$', w):
                table[w] = None


def expand_target(raw, whole, cwd):
    """Every path an rm target can stand for, or None when a variable in it is unknown."""
    t = raw.replace('$$', '0')
    if cwd:
        t = t.replace('$(pwd)', cwd).replace('`pwd`', cwd)
    if '$(git rev-parse --show-toplevel)' in t:
        state, top = git_out(cwd, 'rev-parse', '--show-toplevel') if cwd else ('unknown', '')
        if state != 'ok' or not top.strip():
            return None
        t = t.replace('$(git rev-parse --show-toplevel)', real(top.strip()))
    if '`' in t or '$(' in t:
        return None
    out = ['']
    pos = 0
    for m in re.finditer(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)', t):
        vals = variable_values(m.group(1) or m.group(2), whole, cwd)
        if vals is None:
            return None
        out = [o + t[pos:m.start()] + v for o in out for v in vals][:40]
        pos = m.end()
    out = [o + t[pos:] for o in out]
    return None if any('$' in o for o in out) else out


def tilde(t):
    """A path that starts with ~ written out: ~ and ~/x for this user, ~name for another.
    None when the name is no user (the shell would then leave it as it is; the guard stops)."""
    if not t.startswith('~'):
        return t
    if t == '~' or t.startswith('~/'):
        return HOME + t[1:]
    full = os.path.expanduser(t)
    return None if full.startswith('~') else full


def repo_of(path, root):
    """The repository a path belongs to: the nearest folder with a .git between the path and
    the project folder, else the project folder."""
    cur = path if os.path.isdir(path) else os.path.dirname(path)
    while inside(cur, root) and cur != root:
        if os.path.exists(os.path.join(cur, '.git')):
            return cur
        cur = os.path.dirname(cur)
    return root


def shell_glob(pattern, raw):
    """The paths a shell wildcard stands for, read the way a shell reads it where Python's
    glob differs: "[^a]" means "not a", and "**" reaches every level (zsh, bash with
    globstar). A dot pattern that could stand for "." or ".." is stopped: older shells let
    ".*" mean the folder itself and the one above."""
    import glob
    pattern = pattern.replace('[^', '[!')
    for part in pattern.split('/'):
        # A shell matches a leading dot only when the pattern spells it out. Such a pattern
        # is safe only when at least one more plain character follows the dot before the
        # first wildcard (".pytest_cache*"): then it cannot stand for "." or "..". The guard
        # does not try to work out what a bracket or a named class matches.
        if part.startswith('.') and any(c in part for c in '*?['):
            plain = re.match(r'[^*?\[]*', part).group(0)
            if len(plain) < 2 or plain == '..':
                raise Block(f"rm -r on '{raw}': a shell may read this pattern as '.' or '..', "
                            "the folder itself or the one above.", "Name the folders you mean.")
    return glob.glob(pattern, recursive=True)


def spell_out(t, cwd, raw=None):
    """A target with a brace list or a wildcard, written out as the shell would: {a,b} becomes
    two targets, also when nested, and s* becomes the names it matches. A wildcard that matches
    nothing deletes nothing. The bare forms *, ./* and x/* are left as they are: they have
    rules of their own. What cannot be written out in full (a range like {1..3}, too many
    results) is stopped, never cut short."""
    import glob
    raw = raw or t
    out, guard = [t], 0
    while True:
        k = next((i for i, o in enumerate(out) if re.search(r'\{[^{}]*,[^{}]*\}', o)), None)
        if k is None:
            break
        o = out.pop(k)
        m = re.search(r'\{([^{}]*,[^{}]*)\}', o)
        out[k:k] = [o[:m.start()] + part + o[m.end():] for part in m.group(1).split(',')]
        guard += 1
        if guard > 200 or len(out) > 64:
            raise Block(f"rm -r on '{raw}': the brace list stands for too many paths to check.",
                        "Name the folders one by one.")
    if any('{' in o and '}' in o for o in out):
        raise Block(f"rm -r on '{raw}': the guard cannot write out this brace expression.",
                    "Name the folders one by one.")
    final = []
    for o in out:
        tail = o.rstrip('/').rsplit('/', 1)[-1]
        if any(c in o for c in '*?[') and tail not in ('*', '.*'):
            if not cwd and not os.path.isabs(o):
                final.append(o)         # no known folder: the caller stops a relative target
                continue
            found = shell_glob(o if os.path.isabs(o) else os.path.join(cwd, o), raw)
            if len(found) > 200:
                raise Block(f"rm -r on '{raw}': the wildcard matches more than 200 paths.",
                            "Name the folders you mean.")
            final += found
        else:
            final.append(o)
    return final


def check_rm(args, cwd, whole):
    flags = [a for a in args if a.startswith('-') and a != '--']
    recursive = any(a in ('--recursive',) or (not a.startswith('--') and re.search(r'[rR]', a)) for a in flags)
    if not recursive:
        return
    root = project_root()
    home = real(HOME)
    for raw in [a for a in args if not a.startswith('-')]:
        candidates = [raw]
        if '$' in raw or '`' in raw:
            candidates = expand_target(raw, whole, cwd)
            if candidates is None:
                names = re.findall(r'\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?', raw)
                raise Block(f"rm -r on '{raw}': the target holds a variable the guard cannot resolve. "
                            "If it is empty, this deletes from the root.",
                            "Print the variable first, then delete the exact path.")
        written_out = []
        for t in candidates:
            t = tilde(t)
            if t is None:
                raise Block(f"rm -r on '{raw}': the guard cannot tell whose home folder that is.",
                            "Use the full path of the folder you mean.")
            written_out += spell_out(t, cwd, raw)
        import glob
        spelled = []
        for t in written_out:
            if t.rstrip('/').rsplit('/', 1)[-1] in ('*', '.*'):
                t = t.rstrip('/')           # "*/" names every folder: the same as "*"
            # "*/*" and "*/src/*": everything inside each folder the first part matches
            for end in ('/*', '/.*'):
                head = t[:-len(end)] if t.endswith(end) else ''
                if head and any(c in head for c in '*?[') and (cwd or os.path.isabs(head)):
                    parts = head.split('/')
                    found = [f.rstrip('/') for f in shell_glob(head if os.path.isabs(head) else os.path.join(cwd, head), raw)
                             if os.path.isdir(f)]
                    if len(found) > 200:
                        raise Block(f"rm -r on '{raw}': the wildcard matches more than 200 folders.",
                                    "Name the folders you mean.")
                    if not found:
                        # the guard sees no match; the shell may. Check the folder the first
                        # wildcard stands in, as if everything in it were named
                        k = next(i for i, q in enumerate(parts) if any(c in q for c in '*?['))
                        found = ['/'.join(parts[:k]) or ('/' if head.startswith('/') else '.')]
                    spelled += [f + end for f in found]
                    break
            else:
                spelled.append(t)
        for t in spelled:
            if t.rstrip('/').rsplit('/', 1)[-1] in ('*', '.*'):
                t = t.rstrip('/')           # "*/" names every folder: the same as "*"
            star = t in ('*', '.*', './*', './.*') or t.endswith('/*') or t.endswith('/.*')
            base = t[:-1].rstrip('/') if star else t.rstrip('/')
            if star and base in ('', '.'):
                base = '.'
            if cwd is None and not os.path.isabs(base):
                raise Block(f"rm -r on '{raw}' after a cd the guard cannot follow. It cannot tell which folder this deletes.",
                            "Use the full path of the folder you mean.")
            path = real(base if os.path.isabs(base) else os.path.join(cwd, base or '/'))
            if t.startswith('/') and base == '':
                path = '/'
            if is_temp(path) or is_cache(path):
                continue
            label, safer = None, "Delete the exact sub-folder you mean, or move it to the Trash instead."
            if path == '/':
                label = 'the root folder'
            elif path == home:
                label = 'your home folder'
            elif os.path.dirname(path) in ('/', home):
                label = f"a top-level folder ({path})"
            elif inside(root, path):
                label = 'the whole project folder' if path == root else f"a parent of the project ({path})"
            elif os.path.basename(path) == '.git':
                label = 'the git history (.git)'
            elif not inside(path, root):
                label = f"a folder outside this project ({path})"
            elif root in (home, '/'):
                label = (f"{path}. The session runs in your home folder, so the guard cannot tell a "
                         "project from your own files")
            elif os.path.exists(os.path.join(path, '.git')):
                label = f"a whole git repository ({path})"
            elif os.path.isdir(path) and git_dirty(repo_of(path, root), [path], tracked_only=True, submodules=True):
                label = f"{path}, which holds changes that are not committed"
                safer = "Commit or stash the changes first. A folder git has fully saved can be deleted."
            if label:
                raise Block(f"rm -r would delete {label}.", safer)


def fed_by_narrow_find(cwd):
    """True when the command piped straight into this one is a find that is narrow enough:
    it stays inside the project (or a temp or cache folder), and it has a name or path filter
    that does not match everything. `find . -name __pycache__ | xargs rm -rf` is the ordinary
    cache cleanup."""
    feeder = strip_prefix(ALSO_IN.get('piped_from') or [])
    if not feeder or os.path.basename(feeder[0]) != 'find':
        return False
    args = feeder[1:]
    roots = []
    for a in args:
        if a.startswith('-') or a in ('(', '!'):
            break
        roots.append(a)
    if not plain_rebuildable_find(args):
        return False
    root = project_root()
    base = cwd or ROOT['path'] or HOME
    for r in roots or ['.']:
        if '$' in r or '`' in r:
            return False
        t = tilde(r)
        if t is None:
            return False
        path = real(t if os.path.isabs(t) else os.path.join(base, t))
        if is_temp(path) or is_cache(path):
            continue
        if not inside(path, root) or root in (real(HOME), '/'):
            return False
        if may_be_source(args, repo_of(path, root)):
            return False
    return True


def find_roots_and_patterns(args):
    roots = []
    for a in args:
        if a.startswith('-') or a in ('(', '!'):
            break
        roots.append(a)
    patterns = [args[k + 1] for k, a in enumerate(args[:-1]) if a in ('-name', '-iname', '-path', '-ipath')]
    return roots or ['.'], patterns


def plain_rebuildable_find(args, extra_ok=()):
    """True when a find expression can only select things that hold nothing worth keeping.
    The expression may be one or more branches joined by -o. Every branch must be a plain AND
    of harmless tests and must contain a -name/-path with a name from REBUILDABLE, or -empty
    together with -type d (git does not track an empty folder; an empty file such as
    __init__.py or .gitkeep can matter). A branch without such a test, a test this guard
    does not know, or brackets can select something else, and then the find is not narrow.
    "-not -path X" and "! -name X" are allowed: leaving something out only narrows.
    extra_ok: actions allowed at the end of a branch, for example -delete."""
    k = 0
    while k < len(args) and not args[k].startswith('-') and args[k] not in ('(', '!'):
        k += 1                                      # the roots
    selects = False                                 # this branch has a rebuildable name or -empty
    empty = folders = False                         # -empty and -type d seen in this branch
    acted = False                                   # this branch has reached its delete action
    branches = 0
    while k < len(args):
        a = args[k]
        if a in ('-o', '-or'):
            if not selects:
                return False
            selects, acted, branches = False, False, branches + 1
            empty = folders = False
            k += 1
        elif acted:
            return False                            # nothing may follow the action in a branch
        elif a in ('-delete', '-exec') and a in extra_ok and not selects:
            return False                            # an action before the name test applies to everything
        elif a in ('!', '-not'):
            if k + 2 >= len(args) or args[k + 1] not in ('-name', '-iname', '-path', '-ipath'):
                return False
            k += 3                                  # leaves something out: any pattern is fine
        elif a in ('-name', '-iname', '-path', '-ipath'):
            if k + 1 >= len(args) or args[k + 1] not in REBUILDABLE:
                return False
            selects = True
            k += 2
        elif a == '-empty':
            empty = True
            selects = selects or folders
            k += 1
        elif a == '-type':
            if k + 1 < len(args) and args[k + 1] == 'd':
                folders = True
                selects = selects or empty
            k += 2
        elif a in ('-maxdepth', '-mindepth'):
            k += 2
        elif a in ('-prune', '-print', '-print0', '-depth', '-a', '-and'):
            k += 1
        elif a in extra_ok and a != '-exec':
            acted = True
            k += 1
        elif a == '-exec' and '-exec' in extra_ok:
            # -exec rm [options] {} + or ;  and nothing else
            j = k + 1
            if j >= len(args) or args[j].rsplit('/', 1)[-1] != 'rm':
                return False
            j += 1
            while j < len(args) and args[j].startswith('-'):
                j += 1
            if j + 1 >= len(args) or args[j] != '{}' or args[j + 1] not in ('+', ';', '\\;'):
                return False
            acted = True
            k = j + 2
        else:
            return False
    return selects


def may_be_source(args, repo):
    """True when the find selects by a name that is sometimes source, and something under
    such a name is not saved in git: a changed tracked file, or a file git has never seen
    and does not ignore. Submodules are asked the same question."""
    names = [args[k + 1] for k, a in enumerate(args[:-1])
             if a in ('-name', '-iname', '-path', '-ipath') and args[k + 1] in SOMETIMES_SOURCE]
    if not names:
        return False
    specs = []
    for n in names:
        # icase: find may match without regard to case (-iname), and so do some file systems
        specs += [':(top,glob,icase)**/' + n, ':(top,glob,icase)**/' + n + '/**']
    return git_dirty(repo, specs, tracked_only=False, submodules=True)


def check_find(args, cwd):
    cwd = cwd or ROOT['path'] or HOME
    if '-delete' not in args and not ('-exec' in args and 'rm' in args):
        return
    roots, patterns = find_roots_and_patterns(args)
    filtered = bool(patterns) or any(a in ('-regex', '-mtime', '-mmin', '-newer', '-size', '-empty') for a in args)
    everything = any(q.strip('*?.') == '' for q in patterns)
    rebuildable = plain_rebuildable_find(args, extra_ok=('-delete', '-exec'))
    root = project_root()
    for r in roots:
        t = tilde(re.sub(r'\$\{?HOME\}?', HOME, r))
        if t is None:
            raise Block(f"find with a delete on '{r}': the guard cannot tell whose home folder that is.",
                        "Use the full path.")
        path = real(t if os.path.isabs(t) else os.path.join(cwd, t))
        if is_temp(path) or is_cache(path):
            continue
        broad = path in ('/', real(HOME)) or os.path.dirname(path) == '/'
        whole_project = inside(root, path) or not inside(path, root)
        # the cache-cleanup form is trusted only inside the project, and only when its names
        # do not cover uncommitted source
        narrow = rebuildable and inside(path, root) and root not in (real(HOME), '/') \
            and not may_be_source(args, repo_of(path, root))
        if rebuildable and inside(path, root) and not narrow and root not in (real(HOME), '/'):
            raise Block(f"find with a delete on '{r}' by a name that is usually build output, but here "
                        "something under that name is not saved in git.",
                        "Run it without the delete first and read the list, or commit the files.")
        if rebuildable and not inside(path, root):
            raise Block(f"find with a delete on '{r}', a folder outside this project.",
                        "Run it without the delete first and read the list.")
        if broad or everything or (whole_project and not filtered and not narrow):
            raise Block(f"find with a delete on '{r}'" + ('' if filtered and not everything else ' and no real filter') + '.',
                        "Run it without the delete first and read the list.")
        if not narrow and os.path.isdir(path) and git_dirty(repo_of(path, root), [path], tracked_only=True, submodules=True):
            raise Block(f"find with a delete on '{r}', which holds changes that are not committed.",
                        "Commit or stash the changes first, or run it without the delete and read the list.")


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
    shorts = ''.join(o[1:] for o in opts if o.startswith('-') and not o.startswith('--'))

    # What this command line has already saved. Only a full stash or a full commit counts, only
    # for the same folder, and only while the commands are joined by '&&' (Folders forgets it at
    # the first ';', '||' or pipe, because the stash or commit may have failed).
    here = real(folder)
    if sub == 'stash' and (not opts or opts[0] in ('push', 'save') or opts[0].startswith('-')):
        rest_opts = opts[1:] if opts and opts[0] in ('push', 'save') else opts
        partial, skip = False, False
        for o in rest_opts:
            if skip:
                skip = False
            elif o in ('-m', '--message'):
                skip = True
            elif o not in ('-u', '--include-untracked', '-a', '--all', '-q', '--quiet'):
                partial = True      # a path, --patch, --staged, --keep-index, --help, anything else
        if not partial:
            CHAIN['saved'] = here
        return
    if sub == 'stash' and opts and opts[0] in ('pop', 'apply', 'branch'):
        CHAIN['saved'] = CHAIN['added'] = None      # the changes are back in the work tree
        return
    if sub == 'add':
        if any(o in ('-A', '--all') for o in opts):
            CHAIN['added'] = here
        elif any(o in ('.', '-u', '--update') for o in opts):
            state, top = git_out(folder, 'rev-parse', '--show-toplevel')
            if state == 'ok' and real(top.strip()) == here:
                CHAIN['added'] = here
        return
    if sub == 'commit':
        if 'a' in shorts or '--all' in opts or CHAIN['added'] == here:
            CHAIN['saved'] = here
        return
    already_saved = CHAIN['saved'] == here

    def lose_if_dirty(what):
        if not already_saved and git_dirty(folder):
            raise Block(f"{what} would throw away changes that are not committed.",
                        "Run `git stash` first (it keeps the changes), or commit them.")

    def lose_paths(what, paths):
        """A whole folder named: stopped when it holds uncommitted changes to tracked files.
        One file is the ordinary way to take back an edit, and passes."""
        for q in paths:
            if q in ('.', './', ':/', '*'):
                lose_if_dirty(what + ' .')
            elif not already_saved and os.path.isdir(os.path.join(folder, q)) \
                    and git_dirty(folder, [q], tracked_only=True):
                raise Block(f"{what} {q} would throw away the uncommitted changes in that folder.",
                            "Name the single files you mean, or run `git stash` first.")

    if sub == 'reset' and '--hard' in opts:
        lose_if_dirty('git reset --hard')
    elif sub == 'checkout':
        if any(o in ('-f', '--force') for o in opts):
            lose_if_dirty('git checkout --force')
        if '--' in opts:
            paths = opts[opts.index('--') + 1:]
        else:
            paths = [o for o in opts if not o.startswith('-')
                     and (o in ('.', './', ':/', '*') or os.path.exists(os.path.join(folder, o)))]
        lose_paths('git checkout', paths)
    elif sub == 'restore':
        index_only = ('--staged' in opts or '-S' in opts) and '--worktree' not in opts and '-W' not in opts
        if not index_only:
            lose_paths('git restore', [o for o in opts if not o.startswith('-')])
    elif sub == 'switch':
        if 'f' in shorts or '--force' in opts or '--discard-changes' in opts:
            lose_if_dirty('git switch --discard-changes')
    elif sub == 'clean':
        if ('f' in shorts or '--force' in opts) and 'n' not in shorts and '--dry-run' not in opts:
            raise Block("git clean -f deletes files git does not track. They cannot be brought back.",
                        "Run `git clean -nd` first to see the list.")
    elif sub == 'stash' and opts and opts[0] in ('drop', 'clear'):
        raise Block(f"git stash {opts[0]} deletes saved work.",
                    "Run `git stash list` and `git stash show -p` first.")
    elif sub == 'submodule' and 'foreach' in opts:
        inner = opts[opts.index('foreach') + 1:]
        while inner and inner[0] in ('--recursive', '-q', '--quiet'):
            inner = inner[1:]
        if inner:
            scan(' '.join(inner), folder, 2)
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
                named = fed_by_narrow_find(cwd)
                if not named and any(a == '--recursive' or (not a.startswith('--') and re.search(r'[rR]', a)) for a in flags):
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
        rest = [a for a in args if a not in ('exec', 'run', 'dlx', '-y', '--yes', '--')]
        if rest:
            check_simple(rest, cwd, whole, depth, blind)
        return
    if name == 'npm' and args[:1] and args[0] in ('exec', 'x'):
        rest = [a for a in args[1:] if a not in ('-y', '--yes', '--')]
        if rest:
            check_simple(rest, cwd, whole, depth, blind)
        return

    folders = [cwd] + [f for f in ALSO_IN['folders'] if f != cwd]
    words = [a for a in args if not a.startswith('-')]      # the words, without options

    def after(word):
        """The arguments that follow this word, or None when it is not there."""
        return args[args.index(word) + 1:] if word in args else None

    def start_inside(rest):
        """A tool that starts another program (docker exec, kubectl exec): try every position."""
        for k, w in enumerate(rest):
            if not w.startswith('-'):
                spend(w)
                check_simple(rest[k:], cwd, whole, depth, blind)

    if name == 'rm':
        for f in folders:
            check_rm(args, f, whole)
    elif name in ('rimraf', 'rmrf'):
        for f in folders:
            check_rm(['-r'] + args, f, whole)
    elif name == 'find':
        for f in folders:
            check_find(args, f)
    elif name == 'git':
        for f in folders:
            check_git(args, f)
    elif name in DB_CLIENTS:
        check_sql(joined, name)
        if '|' in whole or '<<<' in whole:
            check_sql(whole, name)          # the statements may come in through a pipe
    elif name == 'dropdb':
        raise Block("dropdb deletes a database.", "Take a backup first, and let the user run it.")
    elif name in CODE_RUNNERS and any(a in ('-c', '-e', '--eval', '-p', '--print') for a in args):
        for flag in ('-c', '-e', '--eval', '-p', '--print'):
            code = after(flag)
            m = CODE_DESTROY.search(code[0]) if code else None
            if m:
                raise Block(f"a {name} one-liner contains `{m.group(0).strip()[:40]}`.",
                            "Delete the exact path with a plain command the user can read.")
        if name == 'php' and 'artisan' in words and any(a in ('migrate:fresh', 'migrate:reset', 'migrate:refresh', 'db:wipe') for a in args):
            raise Block("This artisan command drops every table.", "Let the user run it.")
    elif name == 'supabase' and after('db') and after('db')[:1] == ['reset']:
        raise Block("supabase db reset wipes the database.", "Let the user run it.")
    elif name == 'wrangler' and 'd1' in words:
        check_sql(joined, 'wrangler d1')
    elif name == 'prisma' and ((after('migrate') or [])[:1] == ['reset'] or '--force-reset' in args
                               or '--accept-data-loss' in args):
        raise Block("This prisma command wipes the database.", "Use `prisma migrate dev`, or let the user run it.")
    elif name in ('php', 'artisan') and ('artisan' in words or name == 'artisan') \
            and any(a in ('migrate:fresh', 'migrate:reset', 'migrate:refresh', 'db:wipe') for a in args):
        raise Block("This artisan command drops every table.", "Let the user run it.")
    elif name.startswith('python') and any(w.endswith('manage.py') for w in words) \
            and (any(a in ('flush', 'sqlflush', 'reset_db') for a in words)
                 or ('migrate' in words and 'zero' in words)):
        raise Block("This Django command empties the database.", "Let the user run it.")
    elif any(re.match(r'^db:(drop|reset|purge|wipe)', a) for a in args) \
            and name in ('rails', 'rake', 'sequelize', 'sequelize-cli', 'bin/rails', 'knex'):
        raise Block("This task drops the database.", "Let the user run it.")
    elif name in ('terraform', 'tofu', 'terragrunt', 'pulumi', 'cdk') \
            and ('destroy' in words or ('apply' in words and '-destroy' in args)):
        raise Block(f"{name} destroy removes the whole setup, data included.",
                    "Show the user the plan of what would be removed, and let them run it.")
    elif name == 'docker-compose' or (name == 'docker' and 'compose' in words):
        rest = args if name == 'docker-compose' else after('compose')
        sub_at = next((k for k, w in enumerate(rest) if w in ('down', 'rm', 'exec', 'run', 'up', 'build', 'ps',
                                                              'logs', 'pull', 'stop', 'start', 'restart')), None)
        sub = rest[sub_at] if sub_at is not None else ''
        tail = rest[sub_at + 1:] if sub_at is not None else []
        vol = any(a in ('-v', '--volumes') or (a.startswith('-') and not a.startswith('--') and 'v' in a) for a in tail)
        if sub == 'down' and vol:
            raise Block("compose down with -v removes the volumes, and the data in them.",
                        "Run `docker compose down` without -v.")
        if sub == 'rm' and vol:
            raise Block("compose rm with -v removes the volumes, and the data in them.", "Leave out -v.")
        if sub in ('exec', 'run'):
            start_inside(tail)
    elif name == 'docker':
        sub = words[0] if words else ''
        tail = after(sub) or []
        if (sub == 'volume' and tail[:1] and tail[0] in ('prune', 'rm')) \
                or (sub == 'system' and tail[:1] == ['prune'] and '--volumes' in args):
            raise Block("This removes docker volumes, and the data in them.", "List them with `docker volume ls` first.")
        if sub == 'rm' and any(a == '--volumes' or (a.startswith('-') and not a.startswith('--') and 'v' in a) for a in tail):
            raise Block("docker rm -v removes the container's volumes, and the data in them.", "Leave out -v.")
        if sub in ('exec', 'run'):
            start_inside(tail)
    elif name == 'kubectl':
        if 'delete' in words and (set(words) & {'namespace', 'namespaces', 'ns'}):
            raise Block("Deleting a namespace removes everything in it.", "Let the user run it.")
        if 'delete' in words and '--all' in args:
            raise Block("kubectl delete --all removes every resource of that kind.", "Let the user run it.")
        if 'exec' in words:
            start_inside(after('--') if '--' in args else after('exec'))
    elif name == 'aws':
        s3 = after('s3') or []
        s3 = [a for a in s3 if not a.startswith('-')][:1]
        if s3 == ['rb']:
            raise Block("aws s3 rb removes a bucket.", "Let the user run it.")
        if s3 == ['rm'] and '--recursive' in args:
            raise Block("aws s3 rm --recursive empties a bucket or prefix.", "Add --dryrun first and read the list.")
        if s3 == ['sync'] and '--delete' in args:
            raise Block("aws s3 sync --delete removes whatever is not in the source.", "Add --dryrun first and read the list.")
        gone = set(words) & {'delete-db-instance', 'delete-db-cluster', 'delete-bucket', 'delete-stack', 'delete-table',
                             'terminate-instances'}
        if gone:
            raise Block(f"aws {sorted(gone)[0]} removes a cloud resource and its data.", "Let the user run it.")
    elif name in ('gsutil', 'gcloud') and (('rm' in words and any(a.startswith('-') and re.search(r'[rR]', a) for a in args))
                                           or 'rb' in words):
        raise Block("This removes storage bucket content.", "Let the user run it.")
    elif name == 'gcloud' and 'delete' in words:
        raise Block("gcloud ... delete removes a cloud resource.", "Let the user run it.")
    elif name == 'az' and 'delete' in words and (set(words) & {'group', 'storage', 'sql', 'vm', 'aks'}):
        raise Block("az ... delete removes a cloud resource and what is in it.", "Let the user run it.")
    elif name == 'gh' and words[:2] == ['repo', 'delete']:
        raise Block("gh repo delete removes the repository on GitHub.", "Let the user run it.")
    elif name.startswith('mkfs'):
        raise Block("mkfs formats a disk.", "Let the user run it.")
    elif name == 'dd' and any(a.startswith('of=/dev/') and a[3:] not in ('/dev/null', '/dev/zero', '/dev/stdout',
                                                                        '/dev/stderr', '/dev/tty') for a in args):
        raise Block("dd would write over a device.", "Let the user run it.")
    elif name == 'diskutil' and args[:1] and args[0].lower().startswith(('erase', 'partition', 'zero', 'secureerase')):
        raise Block("diskutil would erase a disk.", "Let the user run it.")


def scan(text, cwd, depth=0):
    if depth > 4 or not text.strip():
        return
    spend(text)
    trusted = not unclear_quoting(text)
    if depth == 0 and not trusted:
        blind_check(text, cwd)      # the whole text, here-documents included, quotes ignored
        # A $'...' string is also read written out. Both spellings are checked, so writing it
        # out can only add a stop.
        expanded = expand_dollar_quotes(text)
        if expanded != text:
            blind_check(expanded, cwd)
            scan(expanded, cwd, depth + 1)
    if depth == 0:
        CHAIN['saved'] = CHAIN['added'] = None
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
            ALSO_IN['vars'] = where.vars
            ALSO_IN['piped_from'] = where.feeder()
            check_simple(cmd, now[0], text, depth)
        where.after_command(cmd, joiner)
    ALSO_IN['folders'] = []
    # command substitutions on the command line are commands too
    for inner in substitutions(text, trusted):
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
        new = not os.path.exists(EVENT_LOG)
        with open(EVENT_LOG, 'a') as fh:
            fh.write(json.dumps({'ts': int(time.time()), 'hook': 'destroy-guard', 'event': 'block',
                                 'detail': reason}) + '\n')
        if new:
            os.chmod(EVENT_LOG, 0o600)      # it records paths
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
    if not isinstance(command, str):
        command = str(command)
    cwd = data.get('cwd') or os.getcwd()
    ROOT['path'] = cwd
    ROOT['root'] = None         # the project folder, found when a rule first needs it
    ROOT['whole'] = command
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
