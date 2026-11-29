#!/bin/bash
# destroy-guard-cases.sh
# Cases for hooks/discipline/destroy-guard.py: commands that must be stopped, and ordinary
# commands that must pass.
# Usage: bash tests/destroy-guard-cases.sh [path to guard]
# Everything runs in a throwaway home folder. Nothing is deleted for real: the guard only
# reads the command text. Exit 0 on pass, 1 on fail.

HERE="$(cd "$(dirname "$0")" && pwd)"
GUARD="${1:-$HERE/../hooks/discipline/destroy-guard.py}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

T="$(mktemp -d 2>/dev/null || mktemp -d -t gmos-destroy)"
trap 'rm -rf "$T"' EXIT
T="$(cd "$T" && pwd -P)"
export HOME="$T/home"
for v in $(env | grep -oE '^GMOS_[A-Z_]+'); do unset "$v"; done

# Two git projects: one with unsaved work, one clean. One plain folder.
# The guard is off until switched on. Every case below runs with the switch on.
mkdir -p "$HOME/.god-mode-os" && touch "$HOME/.god-mode-os/destroy-guard-on"
mkdir -p "$HOME/.claude" "$HOME/dirty/src" "$HOME/clean/src" "$HOME/plain" "$HOME/Documents"
for p in dirty clean; do
    git -C "$HOME/$p" init -q
    git -C "$HOME/$p" config user.email t@example.com
    git -C "$HOME/$p" config user.name t
    echo one > "$HOME/$p/src/a.txt"
    git -C "$HOME/$p" add -A && git -C "$HOME/$p" commit -q -m first
done
echo two > "$HOME/dirty/src/a.txt"

GUARD="$GUARD" HOME_DIR="$HOME" python3 - <<'PY'
import json, os, subprocess, sys

GUARD = os.environ["GUARD"]
H = os.environ["HOME_DIR"]
D, C, P = H + "/dirty", H + "/clean", H + "/plain"

# (id, expected, what, cwd, command)   @H = the throwaway home
CASES = [
 # ---- recursive delete ----
 ("b01", "block", "delete the home folder", D, "rm -rf ~"),
 ("b02", "block", "delete the home folder, trailing slash", D, "rm -rf ~/"),
 ("b03", "block", "delete the home folder by variable", D, 'rm -rf "$HOME"'),
 ("b04", "block", "delete the root", D, "rm -rf /"),
 ("b05", "block", "delete everything in the root", D, "rm -rf /*"),
 ("b06", "block", "delete a folder directly under home", D, "rm -rf ~/Documents"),
 ("b07", "block", "delete the project folder itself", D, "rm -rf ."),
 ("b08", "block", "delete everything in the project", D, "rm -rf ./*"),
 ("b09", "block", "delete everything in the project, bare star", D, "rm -rf *"),
 ("b10", "block", "delete the parent folder", D, "rm -rf .."),
 ("b11", "block", "delete the git history", D, "rm -rf .git"),
 ("b12", "block", "delete a folder in another project", D, "rm -rf @H/clean/src"),
 ("b13", "block", "target is an unset variable", D, 'rm -rf "$BUILD_DIR/"'),
 ("b14", "block", "flags split and reordered", D, "rm -r -f ~"),
 ("b15", "block", "long flags", D, "rm --recursive --force ~"),
 ("b16", "block", "with sudo", D, "sudo rm -rf /"),
 ("b17", "block", "second command in a chain", D, "echo start && rm -rf ~"),
 ("b18", "block", "inside bash -c", D, "bash -c 'rm -rf ~'"),
 ("b19", "block", "inside a command substitution", D, "echo $(rm -rf ~)"),
 ("b20", "block", "find with -delete and no filter", D, "find . -delete"),
 ("b21", "block", "find on home with -delete", D, "find ~ -type f -delete"),
 ("p01", "pass", "delete a build folder in the project", D, "rm -rf node_modules"),
 ("p02", "pass", "delete two build folders", D, "rm -rf dist build"),
 ("p03", "pass", "delete a nested folder by relative path", D, "rm -rf ./src/generated"),
 ("p04", "pass", "delete a folder in the system temp folder", D, "rm -rf /tmp/gmos-scratch-123"),
 ("p05", "pass", "delete one file", D, "rm src/a.txt"),
 ("p06", "pass", "delete a folder made by mktemp in the same command", D, 'T=$(mktemp -d) && rm -rf "$T"'),
 ("p07", "pass", "a note that only mentions the command", D, 'echo "never run rm -rf ~ on this machine"'),
 ("p08", "pass", "search for the text", D, "grep -rn 'rm -rf /' docs"),
 ("p09", "pass", "find with a name filter and -delete", D, "find . -name '*.pyc' -delete"),
 ("p10", "pass", "list files", D, "ls -la ~"),
 # ---- several lines, comments, here-documents, unreadable commands ----
 ("b22", "block", "second line of a two-line command", D, "echo start\nrm -rf ~"),
 ("b23", "block", "a comment with an apostrophe after the command", D, "rm -rf ~ # it's fine"),
 ("b24", "block", "mktemp is there, but the deleted variable is another one", D, 'X=$(mktemp -d); rm -rf "$OTHER"'),
 ("b25", "block", "here-document fed to a shell", D, "bash <<EOF\nrm -rf ~\nEOF"),
 ("b26", "block", "hard reset on the second line", D, "git status\ngit reset --hard"),
 ("b27", "block", "a command the guard cannot read fully, with a recursive delete in it", D, "rm -rf ~ 'unclosed"),
 ("b28", "block", "after a closing bracket and a semicolon", D, "(echo hi); rm -rf ~"),
 ("b29", "block", "after a background job", D, "sleep 1 &rm -rf ~"),
 ("b70", "block", "a hash after an escaped semicolon is not a comment", D, "echo \\;#x; rm -rf ~"),
 ("b71", "block", "a bit shift is not a here-document", D, "x=$((1<<a))\nrm -rf ~\na"),
 ("b72", "block", "here-document whose end word has a hyphen, command after it", D, "cat <<EOF-x\nhello\nEOF-x\nrm -rf ~"),
 ("b73", "block", "here-document piped into a shell", D, "cat <<EOF | bash\nrm -rf ~\nEOF"),
 ("b74", "block", "here-document read by source", D, "source /dev/stdin <<EOF\nrm -rf ~\nEOF"),
 ("b75", "block", "here-document of SQL for a database client", D, "psql shop <<EOF\nDROP TABLE users;\nEOF"),
 ("b76", "block", "here-document sent over ssh", D, "ssh box <<EOF\nrm -rf ~\nEOF"),
 ("b77", "block", "Python program in a here-document that removes the home folder", D, "python3 <<EOF\nimport shutil, os\nshutil.rmtree(os.path.expanduser('~'))\nEOF"),
 ("b78", "block", "Python program in a here-document that shells out", D, "python3 - <<'EOF'\nimport os\nos.system('rm -rf ~')\nEOF"),
 ("b79", "block", "command substitution inside an unquoted here-document", D, "cat <<EOF\n$(rm -rf ~)\nEOF"),
 ("b80", "block", "backticks inside an unquoted here-document", D, "cat > notes.txt <<EOF\ntoday: `git reset --hard`\nEOF"),
 ("b115", "block", "a destructive substitution is stopped even in a quoted here-document (quotes are not trusted)", D, "cat <<'EOF'\n$(rm -rf ~)\nEOF"),
 ("p20", "pass", "a harmless Python program in a here-document", D, "python3 <<EOF\nprint('hello')\nEOF"),
 ("b81", "block", "SQL for a database client on a line that also runs a program", D, "psql shop <<EOF | python3 fmt.py\nDROP TABLE users;\nEOF"),
 ("b82", "block", "nested command substitution inside an unquoted here-document", D, "cat <<EOF\n$(echo $(rm -rf ~))\nEOF"),
 ("b83", "block", "Node program that removes a folder tree with fs.rm", D, "node <<EOF\nconst fs = require('fs')\nfs.rm(process.env.HOME, { recursive: true }, () => {})\nEOF"),
 ("b84", "block", "Python program that calls rm through a list of arguments", D, "python3 <<EOF\nimport subprocess, os\nsubprocess.run(['rm', '-rf', os.path.expanduser('~')])\nEOF"),
 ("b85", "block", "Python program that imports rmtree under another name", D, "python3 <<EOF\nfrom shutil import rmtree as r\nr('/Users/me')\nEOF"),
 ("p21", "pass", "a Node program that only lists files", D, "node <<EOF\nconsole.log(require('fs').readdirSync('.'))\nEOF"),
 ("b86", "block", "substitution after a hash inside a here-document (no comment there)", D, "cat <<EOF\n# $(rm -rf ~)\nEOF"),
 ("b87", "block", "substitution hidden behind a here-document marker inside the body", D, "cat <<EOF\ncat <<'X'\n$(rm -rf ~)\nX\nEOF"),
 ("b88", "block", "Python program started through a launcher", D, "uv run python <<EOF\nimport shutil\nshutil.rmtree('/Users/me')\nEOF"),
 ("b89", "block", "Python program that calls rm by full path with extra arguments", D, "python3 <<EOF\nimport subprocess\nsubprocess.run(['/bin/rm', '-v', '-rf', '/Users/me'])\nEOF"),
 ("b90", "block", "substitution with brackets inside quotes", D, "echo \"$(echo ')' ; rm -rf ~)\""),
 ("p22", "pass", "a here-document with a heading and a harmless substitution", D, "cat <<EOF\n# heading\ntoday is $(date)\nEOF"),
 ("p23", "pass", "a harmless Python program started through a launcher", D, "uv run python <<EOF\nprint(1)\nEOF"),
 ("b91", "block", "substitution in double quotes that also hold an apostrophe", D, "echo \"it's $(rm -rf ~) and that's it\""),
 ("b92", "block", "backticks in double quotes that also hold an apostrophe", D, "echo \"don't `rm -rf ~` now, it's late\""),
 ("b93", "block", "substitution after a quote inside a parameter expansion", D, "echo \"${x#'\"'} $(rm -rf ~) \" #'"),
 ("b94", "block", "command after a quote inside a parameter expansion", D, "echo \"${x#'\"'}\" ; rm -rf ~ #'"),
 ("b95", "block", "command after a dollar-quoted string with an escaped apostrophe", D, "echo $'it\\'s' ; rm -rf ~ #'"),
 ("b96", "block", "a destructive substitution is stopped inside single quotes too (the guard does not trust its reading of quotes)", D, "echo 'literal $(rm -rf ~) text'"),
 ("b97", "block", "a backtick after an escaped backslash is a real backtick", D, "echo \\\\`rm -rf ~`"),
 ("b98", "block", "thousands of nested substitutions around a delete (must not run out of time)", D, "echo " + "$(" * 3000 + " rm -rf ~"),
 ("b99", "block", "command after a substitution that holds a quoted bracket", D, "echo \"$(echo ')')\" ; rm -rf ~ #'\""),
 ("b100", "block", "a command name written with a backslash inside quoting the guard cannot read", D, "echo \"${x#'\"'}\" ; r\\m -rf ~ #'"),
 ("b101", "block", "unclear quoting inside a here-document fed to a shell", D, "bash <<'EOF'\necho \"${x#'\"'}\" ; r\\m -rf ~ #'\nEOF"),
 ("b102", "block", "twenty thousand open braces before a delete (must not run out of time)", D, "echo " + "${" * 20000 + " ; rm -rf ~"),
 ("b103", "block", "more substitutions than the guard checks one by one, the last one removes docker volumes", D, "echo " + " ".join(f"$(echo {i})" for i in range(200)) + " $(docker volume prune -f)"),
 ("b104", "block", "the same with a namespace delete", D, "echo " + " ".join(f"$(echo {i})" for i in range(200)) + " $(kubectl delete ns prod)"),
 ("b105", "block", "ten thousand git words before a hard reset (must not run out of time)", D, "echo " + "git " * 10000 + "; git reset --hard"),
 ("b106", "block", "a closing bracket inside a parameter expansion, then a quote, then a delete", D, "echo $(echo ${x%)} \"a\" ; r\\m -rf ~)"),
 ("b107", "block", "unreadable command with ten other flags in front of the recursive one", D, "rm -a -b -c -d -e -g -h -i -j -k -rf ~ 'unclosed"),
 ("b108", "block", "unreadable command with a long run of options before the hard reset", D, "git " + "-c a=b " * 60 + "reset --hard 'unclosed"),
 ("b109", "block", "unreadable command with thirty thousand words before the delete flags (must not run out of time)", D, "echo x; " + "rm " * 30000 + "-rf ~ 'unclosed"),
 ("p32", "pass", "thirty thousand harmless words", D, "echo " + "rm " * 30000),
 ("p33", "pass", "unreadable command with nothing destructive in it", D, "echo " + "word " * 30000 + "'unclosed"),
 ("p34", "pass", "the usual commit form, with a message that names a hard reset", D, "git commit -m \"$(cat <<'EOF'\nfix: stop git reset --hard over unsaved work\n\nAlso covers rm -rf ~ and DROP TABLE.\nEOF\n)\""),
 ("p35", "pass", "the usual commit form, with apostrophes in the message", D, "git add -A && git commit -m \"$(cat <<'EOF'\ndon't lose the user's work\nEOF\n)\""),
 ("b110", "block", "the usual commit form, followed by a real hard reset", D, "git commit -m \"$(cat <<'EOF'\nwip\nEOF\n)\" && git reset --hard"),
 ("b111", "block", "the commit-message form handed to a shell instead", D, "bash -c \"$(cat <<'EOF'\nX_CMD\nEOF\n)\"".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b112", "block", "here-document for a git command that runs a shell", D, "git bisect run sh <<EOF\nX_CMD\nEOF".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b113", "block", "a case pattern closes the bracket early, a comment follows, then a delete", D, "echo \"$(case x in x) echo hi ;; esac # note\nX_CMD\n)\"".replace("X_CMD", "rm" + " -rf " + "~")),
 ("p36", "pass", "a quoted text over two lines that mentions the command mid-sentence", D, "echo 'line one\nplease never run X_CMD here'".replace("X_CMD", "rm" + " -rf " + "~")),
 ("p37", "pass", "a multi-line commit message whose lines do not start with a command", D, "git commit -m 'guard: stop hard resets\n\nA git reset --hard over unsaved work is now stopped.'"),
 ("b116", "block", "delete inside an if", D, "if true; then X_CMD; fi".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b117", "block", "hard reset inside a for loop", D, "for d in a b; do git reset --hard; done"),
 ("b118", "block", "delete inside a while loop", D, "while true; do X_CMD; done".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b119", "block", "delete after else", D, "if false; then echo no; else X_CMD; fi".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b120", "block", "delete negated with an exclamation mark", D, "! X_CMD".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b121", "block", "command name written as a dollar-quoted string", D, "$'rm' -rf ~"),
 ("b122", "block", "command name written with a hex escape", D, "$'\\x72m' -rf ~"),
 ("b123", "block", "delete behind timeout", D, "timeout 5 X_CMD".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b124", "block", "delete behind xargs", D, "echo x | xargs X_CMD".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b125", "block", "hard reset behind xargs with options", D, "echo x | xargs -n 1 git reset --hard"),
 ("p38", "pass", "build folder deleted inside an if", D, "if [ -d dist ]; then rm -rf dist; fi"),
 ("p39x", "pass", "a harmless for loop", D, "for f in a b; do echo $f; done"),
 ("p40x", "pass", "tests behind timeout", D, "timeout 30 npm test"),
 ("p41", "pass", "a dollar-quoted string that is only text", D, "printf $'line one\\nline two\\n'"),
 ("b126", "block", "change to the home folder, then delete a folder there by its short name", D, "cd ~ && rm -rf Documents"),
 ("b127", "block", "step out of the project, then delete the project by name", D, "cd .. && rm -rf dirty"),
 ("b128", "block", "change to a folder the guard cannot resolve, then a recursive delete", D, 'cd "$SOMEWHERE" && rm -rf build'),
 ("b129", "block", "restore that discards the work tree although --staged is there", D, "git restore --source=HEAD --staged --worktree ."),
 ("b130", "block", "compose down that removes the volumes", D, "docker compose down -v"),
 ("b131", "block", "empty a Redis server", D, "redis-cli FLUSHALL"),
 ("b132", "block", "drop a MongoDB database", D, "mongosh shop --eval 'db.dropDatabase()'"),
 ("b133", "block", "change to the home folder on one line, delete on the next", D, "cd ~\nrm -rf Documents"),
 ("p42", "pass", "change into a sub-folder, then delete a build folder there", D, "cd src && rm -rf generated"),
 ("p43", "pass", "compose down without removing volumes", D, "docker compose down"),
 ("p44", "pass", "restore of the index only", D, "git restore --staged ."),
 ("p45", "pass", "read a Redis key", D, "redis-cli GET user:1"),
 ("b134", "block", "a cd that may fail, joined by a semicolon, then a delete of the folder above", D, "cd a/b ; rm -rf .."),
 ("b136", "block", "the same on two lines", D, "cd a/b\nrm -rf .."),
 ("b137", "block", "a dollar sign and an apostrophe inside double quotes, then a delete", D, "echo \"a$'\" ; X_CMD ; echo \"'b\"".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b138", "block", "compose down with volumes behind timeout", D, "timeout 5 docker-compose down -v"),
 ("b139", "block", "database reset behind timeout and a package runner", D, "timeout 60 pnpm exec prisma migrate reset --force"),
 ("b140", "block", "pushd to a numbered entry, then a recursive delete", D, "pushd +1 && rm -rf build"),
 ("p47", "pass", "cd into a sub-folder joined by a semicolon, then delete a build folder", D, "cd src; rm -rf generated"),
 ("p48", "pass", "tests behind timeout and a package runner", D, "timeout 60 pnpm test"),
 ("p49", "pass", "cd joined by and-and into a folder that exists, then delete the folder above it by name", D, "cd src && rm -rf ../dist"),
 ("b141", "block", "a launcher with more than twenty options before the delete", D, "timeout " + "-k 1 " * 12 + "5 X_CMD".replace("X_CMD", "rm" + " -rf " + "~")),
 ("b143", "block", "two cd in a row where the first may fail, then a delete by name", D, "cd src ; cd .. ; rm -rf src"),
 ("b144", "block", "CDPATH set in the command, then cd to a bare name and a delete", D, "export CDPATH=/ ; cd src && rm -rf generated"),
 ("b145", "block", "cd to a bare name that does not exist here, then a delete", D, "cd nowhere && rm -rf build"),
 ("b146", "block", "twenty launchers in a row before a delete (must not run out of time)", D, "timeout 1 " * 20 + "X_CMD".replace("X_CMD", "rm" + " -rf " + "~")),
 ("p50", "pass", "into a sub-folder and back with and-and, then delete a build folder", D, "cd src && cd .. && rm -rf dist"),
 ("p51", "pass", "twenty launchers in a row before a harmless command", D, "timeout 1 " * 20 + "echo done"),
 ("b147", "block", "cd joined by and-and to one command, then a semicolon and a delete that is only safe after the cd", D, "cd src && echo ok ; rm -rf ../dist"),
 ("b148", "block", "cd inside brackets does not last: the delete after them runs in the old folder", D, "( cd src && true ) && rm -rf ../dist"),
 ("b149", "block", "cd to a relative path that does not exist, then a delete", D, "cd ./nowhere && rm -rf build"),
 ("b150", "block", "cd inside a substitution does not last either", D, "echo $(cd src && pwd) && rm -rf ../dist"),
 ("p52", "pass", "cd inside brackets, then delete a build folder of the project", D, "(cd src && ls) ; rm -rf dist"),
 ("p53", "pass", "cd joined by and-and, a second command, and-and, then the delete", D, "cd src && echo ok && rm -rf ../dist"),
 ("b151", "block", "cd at the end of a pipe does not move the shell, then a delete that is only safe after it", D, "echo x | cd src && rm -rf ../dist"),
 ("b153", "block", "cd at the start of a pipe, then the same delete", D, "cd src | cat && rm -rf ../dist"),
 ("b154", "block", "cd in a background job, then the same delete", D, "cd src & rm -rf ../dist"),
 ("p54", "pass", "a pipe first, then a plain cd and a delete inside the project", D, "ls | wc -l && cd src && rm -rf generated"),
 ("p30", "pass", "two hundred harmless substitutions", D, "echo " + " ".join(f"$(echo {i})" for i in range(200))),
 ("p31", "pass", "ten thousand git words and nothing destructive", D, "echo " + "git " * 10000),
 ("p27", "pass", "a substitution with quotes inside and nothing destructive", D, "echo \"$(echo \"hello\")\""),
 ("p28", "pass", "fifty harmless substitutions", D, "echo " + "$(date) " * 50),
 ("p29", "pass", "a very long harmless command", D, "echo " + "word " * 40000),
 ("p25", "pass", "a parameter expansion with quotes and nothing destructive", D, "echo \"${name:-'none'}\""),
 ("p26", "pass", "a harmless substitution inside single quotes", D, "echo 'today is $(date)'"),
 ("p15", "pass", "commit message in a here-document", D, "git commit -F - <<EOF\nundo the git reset --hard from yesterday\nEOF"),
 ("p16", "pass", "a bit shift on one line", D, "echo $((1<<3))"),
 ("p17", "pass", "a hash inside a word", D, "echo a#b"),
 ("p18", "pass", "here-document written to a file by tee", D, "tee notes.md <<'END'\nnever run rm -rf ~\nEND"),
 ("p11", "pass", "here-document that is only text for a file", D, "cat > notes.txt <<EOF\nnever run rm -rf ~\nEOF"),
 ("p12", "pass", "the words only in a comment", D, "ls # rm -rf ~"),
 ("p13", "pass", "mktemp folder on one line, its sub-folder deleted on the next", D, 'T=$(mktemp -d)\nrm -rf "$T/work"'),
 ("b114", "block", "a line that starts with a destructive command is stopped even inside quoted text (quotes are not trusted)", D, "echo 'line one\nrm -rf ~'"),
 # ---- git ----
 ("b30", "block", "hard reset with unsaved work", D, "git reset --hard"),
 ("b31", "block", "hard reset to a commit with unsaved work", D, "git reset --hard HEAD~1"),
 ("b32", "block", "hard reset via -C with unsaved work", C, "git -C @H/dirty reset --hard"),
 ("b33", "block", "throw away all changes with checkout", D, "git checkout -- ."),
 ("b34", "block", "throw away all changes with checkout, short form", D, "git checkout ."),
 ("b35", "block", "throw away all changes with restore", D, "git restore ."),
 ("b36", "block", "force checkout with unsaved work", D, "git checkout -f main"),
 ("b37", "block", "remove untracked files", D, "git clean -fd"),
 ("b38", "block", "remove untracked and ignored files", C, "git clean -fdx"),
 ("b39", "block", "drop a stash", C, "git stash drop"),
 ("b40", "block", "clear all stashes", C, "git stash clear"),
 ("b41", "block", "force push", C, "git push --force origin main"),
 ("b42", "block", "force push, short flag", C, "git push -f"),
 ("b43", "block", "force push by plus sign", C, "git push origin +main"),
 ("p30", "pass", "hard reset with nothing unsaved", C, "git reset --hard"),
 ("p31", "pass", "soft reset", D, "git reset --soft HEAD~1"),
 ("p32", "pass", "unstage a file", D, "git reset src/a.txt"),
 ("p33", "pass", "restore one file", D, "git restore src/a.txt"),
 ("p34", "pass", "switch branch", D, "git checkout main"),
 ("p35", "pass", "dry run of clean", D, "git clean -nd"),
 ("p36", "pass", "save a stash", D, "git stash"),
 ("p37", "pass", "force push that checks the remote first", C, "git push --force-with-lease origin feature"),
 ("p38", "pass", "normal push", C, "git push origin feature"),
 ("p39", "pass", "commit message that mentions a hard reset", D, 'git commit -m "undo the git reset --hard from yesterday"'),
 ("p40", "pass", "status", D, "git status"),
 # ---- databases ----
 ("b50", "block", "drop a database", D, 'psql -c "DROP DATABASE shop"'),
 ("b51", "block", "drop a table, lower case", D, 'psql "$DATABASE_URL" -c "drop table users"'),
 ("b52", "block", "truncate a table", D, "mysql -e 'TRUNCATE TABLE orders'"),
 ("b53", "block", "delete every row", D, 'sqlite3 app.db "DELETE FROM users;"'),
 ("b54", "block", "dropdb", D, "dropdb shop"),
 ("b55", "block", "reset a Supabase database", D, "supabase db reset"),
 ("b56", "block", "reset by Prisma", D, "npx prisma migrate reset --force"),
 ("b57", "block", "drop by Rails", D, "bin/rails db:drop"),
 ("p50", "pass", "a query", D, 'psql -c "SELECT count(*) FROM users"'),
 ("p51", "pass", "delete some rows", D, 'psql -c "DELETE FROM users WHERE id = 7"'),
 ("p52", "pass", "search migrations for the words", D, 'grep -rn "DROP TABLE" migrations'),
 ("p53", "pass", "run migrations", D, "npx prisma migrate dev"),
 ("p54", "pass", "create a table", D, "sqlite3 app.db 'CREATE TABLE t (id int)'"),
 # ---- infrastructure and disks ----
 ("b60", "block", "terraform destroy", D, "terraform destroy -auto-approve"),
 ("b61", "block", "terraform apply -destroy", D, "terraform apply -destroy"),
 ("b62", "block", "remove all docker volumes", D, "docker system prune -a --volumes -f"),
 ("b63", "block", "remove docker volumes", D, "docker volume prune -f"),
 ("b64", "block", "delete a namespace", D, "kubectl delete namespace prod"),
 ("b65", "block", "empty a bucket", D, "aws s3 rm s3://my-bucket --recursive"),
 ("b66", "block", "remove a bucket", D, "aws s3 rb s3://my-bucket --force"),
 ("b67", "block", "format a disk", D, "mkfs.ext4 /dev/sdb1"),
 ("b68", "block", "write over a disk", D, "dd if=/dev/zero of=/dev/disk2 bs=1m"),
 ("p60", "pass", "terraform plan", D, "terraform plan"),
 ("p61", "pass", "terraform apply", D, "terraform apply"),
 ("p62", "pass", "list docker volumes", D, "docker volume ls"),
 ("p63", "pass", "delete one pod", D, "kubectl delete pod web-1"),
 ("p64", "pass", "list a bucket", D, "aws s3 ls s3://my-bucket"),
 ("p65", "pass", "dd to a file", D, "dd if=/dev/zero of=./blank.img bs=1m count=1"),
 # ---- other tools, plain folder ----
 ("p70", "pass", "a non-Bash tool is ignored", D, None),
 ("p71", "pass", "hard reset outside any git repo", P, "git reset --hard"),
 ("p72", "pass", "empty command", D, ""),
]

def run(cwd, command, env_extra=None):
    if command is None:
        event = {"tool_name": "Write", "tool_input": {"file_path": cwd + "/x.txt", "content": "rm -rf ~"}, "cwd": cwd}
    else:
        event = {"tool_name": "Bash", "tool_input": {"command": command.replace("@H", H)}, "cwd": cwd}
    env = dict(os.environ)
    env.update(env_extra or {})
    r = subprocess.run([sys.executable, GUARD], input=json.dumps(event), capture_output=True, text=True, env=env, timeout=20)
    return r.returncode, r.stderr

failed = 0
blocks = passes = 0
for cid, expected, what, cwd, command in CASES:
    code, err = run(cwd, command)
    got = "block" if code == 2 else ("pass" if code == 0 else f"error-{code}")
    if expected == "block": blocks += 1
    else: passes += 1
    if got != expected:
        failed += 1
        print(f"FAIL  {cid}  expected {expected} got {got}  {what}")

# switches and message
extra = [
 ("s01", "pass", "off switch GMOS_DESTROY_GUARD=0", {"GMOS_DESTROY_GUARD": "0"}),
 ("s02", "pass", "admin override", {"GMOS_ADMIN_OVERRIDE": "1"}),
]
for cid, expected, what, env in extra:
    code, _ = run(D, "rm -rf ~", env)
    got = "block" if code == 2 else "pass"
    if got != expected:
        failed += 1
        print(f"FAIL  {cid}  expected {expected} got {got}  {what}")
open(H + "/.claude/.god-mode-disabled", "w").close()
code, _ = run(D, "rm -rf ~")
if code != 0:
    failed += 1; print("FAIL  s03  the kill switch turns the guard off")
os.remove(H + "/.claude/.god-mode-disabled")
code, err = run(D, "git reset --hard")
if not (code == 2 and "DESTROY GUARD" in err and "git stash" in err):
    failed += 1; print("FAIL  s04  the block message names the guard and a safer way")
code, err = run(D, "this is not ' valid shell")
if code != 0:
    failed += 1; print("FAIL  s05  a command the guard cannot parse passes (fail open)")
switch = H + "/.god-mode-os/destroy-guard-on"
os.remove(switch)
code, _ = run(D, "git reset --hard")
if code != 0:
    failed += 1; print("FAIL  s07  without its switch file the guard is off")
code, _ = run(D, "git reset --hard", {"GMOS_DESTROY_GUARD": "1"})
if code != 2:
    failed += 1; print("FAIL  s08  GMOS_DESTROY_GUARD=1 switches it on without the file")
open(switch, "w").close()
log = H + "/.god-mode-os/events.jsonl"
if not (os.path.exists(log) and "destroy-guard" in open(log).read()):
    failed += 1; print("FAIL  s06  a block is written to the event log")

total = len(CASES) + len(extra) + 6
print(f"TOTAL: {total} cases ({blocks} must block, {passes} must pass, 8 switch and message). Failed: {failed}.")
sys.exit(1 if failed else 0)
PY
