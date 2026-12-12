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
mkdir -p "$HOME/work/proj/sub" && git -C "$HOME/work/proj" init -q
git -C "$HOME/work/proj" config user.email t@example.com && git -C "$HOME/work/proj" config user.name t
echo one > "$HOME/work/proj/sub/f.txt" && git -C "$HOME/work/proj" add -A && git -C "$HOME/work/proj" commit -q -m first
echo two > "$HOME/work/proj/sub/f.txt"
# a project with two submodules: vendor/lib holds an uncommitted change, vendor2/lib is clean
for v in vendor vendor2 vendor3; do
    mkdir -p "$HOME/subm/$v/lib" && git -C "$HOME/subm/$v/lib" init -q
    git -C "$HOME/subm/$v/lib" config user.email t@example.com && git -C "$HOME/subm/$v/lib" config user.name t
    echo one > "$HOME/subm/$v/lib/f.txt"
    mkdir -p "$HOME/subm/$v/lib/build" && echo one > "$HOME/subm/$v/lib/build/gen.py"
    git -C "$HOME/subm/$v/lib" add -A && git -C "$HOME/subm/$v/lib" commit -q -m first
done
git -C "$HOME/subm" init -q
git -C "$HOME/subm" config user.email t@example.com && git -C "$HOME/subm" config user.name t
git -C "$HOME/subm" add -A 2>/dev/null && git -C "$HOME/subm" commit -q -m first
echo two > "$HOME/subm/vendor/lib/f.txt"
echo two > "$HOME/subm/vendor3/lib/build/gen.py"
# a project with a folder named target that git has never seen and does not ignore
mkdir -p "$HOME/unt/tools/target" && git -C "$HOME/unt" init -q
git -C "$HOME/unt" config user.email t@example.com && git -C "$HOME/unt" config user.name t
echo one > "$HOME/unt/a.txt" && git -C "$HOME/unt" add -A && git -C "$HOME/unt" commit -q -m first
echo one > "$HOME/unt/tools/target/x.rs"
# a project where folders with build-like names hold tracked source with uncommitted changes
mkdir -p "$HOME/amb/tools/build" "$HOME/amb/data" "$HOME/amb/pkg/__pycache__" && git -C "$HOME/amb" init -q
git -C "$HOME/amb" config user.email t@example.com && git -C "$HOME/amb" config user.name t
echo one > "$HOME/amb/tools/build/gen.py" && echo one > "$HOME/amb/data/level1.map"
mkdir -p "$HOME/amb/Target" && echo one > "$HOME/amb/Target/x.py"
git -C "$HOME/amb" add -A && git -C "$HOME/amb" commit -q -m first
echo two > "$HOME/amb/tools/build/gen.py" && echo two > "$HOME/amb/data/level1.map"
echo two > "$HOME/amb/Target/x.py"
mkdir -p "$HOME/fakebin"
printf '#!/bin/sh\necho "fatal: unable to read tree" >&2\nexit 128\n' > "$HOME/fakebin/git"
chmod +x "$HOME/fakebin/git"

GUARD="$GUARD" HOME_DIR="$HOME" python3 - <<'PY'
import json, os, subprocess, sys

GUARD = os.environ["GUARD"]
H = os.environ["HOME_DIR"]
D, C, P = H + "/dirty", H + "/clean", H + "/plain"
S, W = D + "/src", H + "/work"
X = "rm" + " -rf " + "~"       # written in pieces so that this file can be edited through a guarded shell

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
 ("p19", "pass", "a destructive substitution in a quoted here-document is only text", D, "cat <<'EOF'\n$(rm -rf ~)\nEOF"),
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
 ("p24", "pass", "a destructive substitution inside single quotes is only text", D, "echo 'literal $(rm -rf ~) text'"),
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

 # ---- from the independent review: ordinary losses that slipped through ----
 ("n01", "block", "checkout of a whole folder over uncommitted changes", D, "git checkout -- src/"),
 ("n02", "block", "restore of a whole folder over uncommitted changes", D, "git restore src/"),
 ("n03", "block", "checkout of a folder from HEAD over uncommitted changes", D, "git checkout HEAD -- src"),
 ("n04", "block", "delete a source folder that holds uncommitted changes", D, "rm -rf src"),
 ("n05", "block", "delete a whole repository from the folder above it", W, "rm -rf proj"),
 ("n06", "block", "recursive delete by relative path when the session runs in the home folder", H, "rm -rf work/proj"),
 ("n07", "block", "terraform destroy with an option before it", D, "terraform -chdir=infra destroy -auto-approve"),
 ("n08", "block", "namespace delete with an option before it", D, "kubectl -n prod delete namespace staging"),
 ("n09", "block", "bucket removal with an option before it", D, "aws --profile prod s3 rb s3://bucket --force"),
 ("n10", "block", "compose down with volumes, with an option before it", D, "docker --context prod compose down -v"),
 ("n11", "block", "SQL piped into a database client", D, "echo 'DROP TABLE users;' | psql \"$DATABASE_URL\""),
 ("n12", "block", "database client started through docker exec", D, "docker exec -i db psql -U postgres -c \"DROP DATABASE app\""),
 ("n13", "block", "database client started through compose exec", D, "docker compose exec db psql -U postgres -c 'DROP TABLE users'"),
 ("n14", "block", "prisma push that resets the database", D, "npx prisma db push --force-reset"),
 ("n15", "block", "prisma reset through npm exec", D, "npm exec prisma migrate reset"),
 ("n16", "block", "Laravel fresh migration", D, "php artisan migrate:fresh"),
 ("n17", "block", "Django flush", D, "python manage.py flush --no-input"),
 ("n18", "block", "forced switch over uncommitted changes", D, "git switch -f main"),
 ("n19", "block", "switch that discards changes", D, "git switch --discard-changes main"),
 ("n20", "block", "hard reset in every submodule", D, "git submodule foreach 'git reset --hard'"),
 ("n21", "block", "Python one-liner that removes a folder tree", D, "python3 -c \"import shutil; shutil.rmtree('src')\""),
 ("n22", "block", "Node one-liner that removes a folder tree", D, "node -e \"require('fs').rmSync('src',{recursive:true})\""),
 ("n23", "block", "rimraf on the project folder", D, "npx rimraf ."),
 ("n24", "block", "pulumi destroy", D, "pulumi destroy --yes"),
 ("n25", "block", "terragrunt destroy", D, "terragrunt destroy"),
 ("n26", "block", "cdk destroy", D, "npx cdk destroy --all"),
 ("n27", "block", "delete a GitHub repository", D, "gh repo delete me/x --yes"),
 ("n28", "block", "recursive delete in a storage bucket", D, "gsutil -m rm -r gs://b"),
 ("n29", "block", "delete a cloud database", D, "aws rds delete-db-instance --db-instance-identifier x"),
 ("n30", "block", "remove a container with its volumes", D, "docker rm -fv db"),
 # ---- from the independent review: ordinary work that was wrongly stopped ----
 ("q01", "pass", "delete build folders in a for loop", D, "for d in dist build .cache; do rm -rf \"$d\"; done"),
 ("q02", "pass", "delete a build folder named in a variable", D, "OUT=dist; rm -rf \"$OUT\""),
 ("q03", "pass", "the same with and-and", D, "BUILD_DIR=./build && rm -rf \"$BUILD_DIR\""),
 ("q04", "pass", "build folder under $PWD", D, "rm -rf \"$PWD/dist\""),
 ("q05", "pass", "build folder under $(pwd)", D, "rm -rf \"$(pwd)/dist\""),
 ("q06", "pass", "build folder under the project variable", D, "rm -rf \"$CLAUDE_PROJECT_DIR/dist\""),
 ("q07", "pass", "folder under the temp variable", D, "rm -rf \"$TMPDIR/gmos-test\""),
 ("q08", "pass", "temp folder named with the process number", D, "rm -rf /tmp/test-$$"),
 ("q09", "pass", "stash, hard reset, unstash", D, "git stash && git reset --hard origin/main && git stash pop"),
 ("q10", "pass", "stash with untracked files, then forced checkout", D, "git stash -u && git checkout -f main"),
 ("q11", "pass", "commit everything, then hard reset to HEAD", D, "git commit -am 'save' && git reset --hard HEAD"),
 ("q12", "pass", "add all, commit, then checkout of everything", D, "git add -A && git commit -m wip && git checkout ."),
 ("q13", "pass", "commit message with a backticked command and a line that starts with one", D, "git commit -m \"$(cat <<'EOF'\ndocs: explain the reset\n\nUse `git reset --hard` only after a stash.\ngit clean -fd is covered too.\nEOF\n)\""),
 ("q14", "pass", "single-quoted commit message with a backticked command", D, "git commit -m 'docs: mention `git clean -fd` in README'"),
 ("q15", "pass", "pull request text that names a delete", D, "gh pr create --title t --body \"$(cat <<'EOF'\n`X_CMD` is now stopped.\nEOF\n)\"".replace("X_CMD", X)),
 ("q16", "pass", "write a script file whose lines are commands", D, "cat > scripts/reset.sh <<'EOF'\n#!/bin/bash\ngit reset --hard\ngit clean -fd\nEOF"),
 ("q17", "pass", "search for two commands with a pattern", D, "rg -n 'git push --force|git reset --hard' docs/"),
 ("q18", "pass", "grep with an alternation", D, "grep -n 'foo\\|git clean -fd' README.md"),
 ("q19", "pass", "print a command name from Python", D, "python3 -c \"print('rm -rf /')\""),
 ("q20", "pass", "Node program that creates folders recursively", D, "node <<'EOF'\nconst fs = require('fs')\nfs.mkdirSync('out/a', { recursive: true })\nEOF"),
 ("q21", "pass", "Python program with a DELETE that has a WHERE", D, "python3 <<'EOF'\ncur.execute('DELETE FROM sessions WHERE expired = 1')\nEOF"),
 ("q22", "pass", "session in a sub-folder of the project: delete a build folder one level up", S, "rm -rf ../dist"),
 ("q23", "pass", "delete a package cache under home", D, "rm -rf ~/.cache/pip"),
 ("q24", "pass", "delete a browser download cache under home", D, "rm -rf ~/Library/Caches/ms-playwright"),
 ("q25", "pass", "work in a new temp folder", D, "cd /tmp && mkdir -p gm-x && cd gm-x && rm -rf ./*"),
 ("q26", "pass", "work in a mktemp folder", D, "cd \"$(mktemp -d)\" && npm init -y && rm -rf node_modules"),
 ("q27", "pass", "delete the files of a build folder with find", D, "find dist -type f -delete"),
 ("q28", "pass", "delete Python cache folders found by name", D, "find . -name __pycache__ | xargs rm -rf"),
 ("q29", "pass", "dd into the null device", D, "dd if=/dev/zero of=/dev/null bs=1m count=1"),
 ("q30", "pass", "compose run with a mount and an argument called down", D, "docker compose run --rm -v ./data:/data app ./import.sh down"),
 ("q31", "pass", "delete a source folder that git has fully saved", C, "rm -rf src"),

 # ---- the conveniences must not become ways around the guard ----
 ("v01", "block", "a well-known variable that the line itself sets to something else", D, "CLAUDE_PROJECT_DIR=/ ; rm -rf \"$CLAUDE_PROJECT_DIR/etc\""),
 ("v02", "block", "an assignment that only stands inside quoted text", D, "echo \"OUT=dist\" ; rm -rf \"$OUT\""),
 ("v03", "block", "a variable that is extended after it was set", D, "OUT=dist; OUT+=/../..; rm -rf \"$OUT\""),
 ("v04", "block", "a cd target that merely contains the word mktemp", D, "cd \"$(echo ~; : mktemp)\" && rm -rf Documents"),
 ("v05", "block", "a find with a name filter elsewhere on the line does not excuse another xargs", D, "find . -name '*.pyc' -print ; echo ~ | xargs rm -rf"),
 ("v06", "block", "find on the home folder feeding a recursive delete", D, "find ~ -name '*.log' | xargs rm -rf"),
 ("v07", "block", "find whose name pattern matches everything, feeding a recursive delete", D, "find . -name '*' | xargs rm -rf"),
 ("v08", "block", "a stash of single paths is not a full stash", D, "git stash push src/a.txt && git reset --hard"),
 ("v09", "block", "stash joined by a semicolon: it may have failed", D, "git stash ; git reset --hard"),
 ("v10", "block", "a patch-mode stash is not a full stash", D, "git stash -p && git reset --hard"),
 ("v11", "block", "TMPDIR set by the line itself", D, "export TMPDIR=~ ; rm -rf \"$TMPDIR/Documents\""),
 ("v12", "block", "a variable read from input", D, "read OUT ; rm -rf \"$OUT\""),
 ("w01", "pass", "a mktemp folder in a variable: cd into it and delete a sub-folder", D, "T=$(mktemp -d) && cd \"$T\" && rm -rf work"),
 ("w02", "pass", "variable set on one line, build folder deleted on the next", D, "OUT=dist\nrm -rf \"$OUT\""),
 ("w03", "pass", "find with a real name filter in the project, feeding the delete directly", D, "find src -name '*.egg-info' | xargs rm -rf"),
 # ---- from the reviewer's recheck ----
 ("x01", "block", "a stash that keeps the index is not a full stash", D, "git stash --keep-index && git checkout ."),
 ("x02", "block", "stash, then pop: the changes are back before the reset", D, "git stash && git stash pop && git reset --hard"),
 ("x03", "block", "a stash in another repository does not save this one", D, "git -C ../clean stash && git reset --hard"),
 ("x04", "block", "stash --help saves nothing", D, "git stash --help && git reset --hard"),
 ("x05", "block", "stash that may have failed, then a reset", D, "git stash || true; git reset --hard"),
 ("x06", "block", "reset that runs only when the commit failed", D, "git commit -am x || git reset --hard"),
 ("x07", "block", "find with a delete on a source folder with uncommitted changes", D, "find src -delete"),
 ("x08", "block", "the same with a type filter", D, "find src -type f -delete"),
 ("x09", "block", "find by a folder name that is not a cache name, feeding a recursive delete", D, "find . -name 'src' | xargs rm -rf"),
 ("x10", "block", "find by file type with a delete while such files have uncommitted changes", D, "find . -name '*.txt' -delete"),
 ("x11", "block", "a wildcard that matches a source folder with uncommitted changes", D, "rm -rf s*"),
 ("x12", "block", "a brace list that names a source folder with uncommitted changes", D, "rm -rf {src,dist}"),
 ("x13", "block", "a folder with uncommitted changes inside a repository below the session folder", W, "rm -rf ./proj/sub"),
 ("x14", "block", "clean in every submodule, written without quotes", D, "git submodule foreach --recursive git clean -fdx"),
 ("x15", "block", "delete every resource in a namespace", D, "kubectl delete all --all -n prod"),
 ("x16", "block", "delete a cloud project", D, "gcloud projects delete my-proj"),
 ("x17", "block", "delete a resource group", D, "az group delete -n rg --yes"),
 ("x18", "block", "terminate cloud machines", D, "aws ec2 terminate-instances --instance-ids i-1"),
 ("x19", "block", "SQL sent through the Cloudflare database command", D, "wrangler d1 execute prod --remote --command \"DROP TABLE users\""),
 ("x20", "block", "prisma push that accepts data loss", D, "npx prisma db push --accept-data-loss"),
 ("x21", "block", "Django migration back to zero", D, "python manage.py migrate app zero"),
 ("y01", "pass", "build folder under the repository's top folder, found by git", D, "rm -rf \"$(git rev-parse --show-toplevel)/dist\""),
 ("y02", "pass", "the npx cache", D, "rm -rf ~/.npm/_npx"),
 ("y03", "pass", "find with a delete on a folder git has fully saved", C, "find src -type f -delete"),
 ("y04", "pass", "a wildcard that matches nothing", D, "rm -rf zz*"),
 ("y05", "pass", "full stash with untracked files and a message, then a reset", D, "git stash -u -m \"wip\" && git reset --hard"),
 # ---- variables, find expressions and brace lists read strictly ----
 ("z01", "block", "a mktemp variable that is set to something else before the cd", D, "T=$(mktemp -d); T=~; cd \"$T\" && rm -rf Documents"),
 ("z02", "block", "a variable changed inside an if", D, "OUT=dist; if true; then OUT=/; fi; rm -rf \"$OUT/etc\""),
 ("z03", "block", "a variable set only when an earlier command succeeds", D, "false && OUT=dist ; rm -rf \"$OUT\""),
 ("z04", "block", "find with an or between a cache name and a source name, feeding a delete", D, "find . -name __pycache__ -o -name src | xargs rm -rf"),
 ("z05", "block", "find whose delete is not tied to the cache name", D, "find . -name '*.pyc' -o -type f -delete"),
 ("z06", "block", "nested brace list that names a source folder with uncommitted changes", D, "rm -rf {dist,{src,build}}"),
 ("z07", "block", "a brace range the guard does not write out", D, "rm -rf src{1..3}"),
 ("z08", "block", "the top folder of another repository after a cd into it", D, "cd ~/work/proj && rm -rf \"$(git rev-parse --show-toplevel)/sub\""),
 ("z09", "block", "a variable set inside brackets", D, "OUT=dist; (OUT=/tmp/x); rm -rf \"$OUT\""),
 ("a01", "pass", "a mktemp folder assigned in quotes, then deleted", D, "T=\"$(mktemp -d)\"; rm -rf \"$T\""),
 ("a02", "pass", "find for cache folders with type and prune, feeding the delete", D, "find . -type d -name __pycache__ -prune | xargs rm -rf"),
 ("a03", "pass", "brace list of build folders", D, "rm -rf {dist,build,.cache}"),
 ("z10", "block", "the home folder of another user, written with a tilde", D, "rm -rf ~root/x"),
 ("z11", "block", "a tilde name that is no user", D, "rm -rf ~nosuchuser12345/x"),
 ("k01", "block", "a path attached right after the mktemp bracket", D, "T=$(mktemp -d)/../.. ; rm -rf \"$T\""),
 ("k02", "block", "a mktemp assignment that is only a prefix of the delete itself", D, "T=$(mktemp -d) rm -rf \"$T\""),
 ("k03", "pass", "mktemp assignment ended by a line break, then the delete", D, "T=$(mktemp -d)\nrm -rf \"$T\""),
 # ---- from the reviewer's final recheck ----
 ("f01", "block", "every folder in the project, written as star slash", D, "rm -rf */"),
 ("f02", "block", "the folder above a mktemp folder", D, "T=$(mktemp -d); rm -rf \"$T/..\""),
 ("f03", "block", "find with an or whose second branch has no cache name, with a recursive delete", D, "find . -name __pycache__ -o -type f -exec rm -rf {} +"),
 ("g01", "pass", "cache folders found by name and removed with -exec, in a tree with uncommitted changes", D, "find . -name __pycache__ -type d -exec rm -rf {} +"),
 ("g02", "pass", "empty folders removed, in a tree with uncommitted changes", D, "find . -type d -empty -delete"),
 ("g03", "pass", "two cache names joined by or, feeding the delete", D, "find . -name '.pytest_cache' -o -name '.mypy_cache' | xargs rm -rf"),
 ("g04", "pass", "build folders by name, leaving out a path, feeding the delete", D, "find . -type d -name dist -not -path './node_modules/*' | xargs rm -rf"),
 ("g05", "pass", "source maps in the build folder, feeding the delete", D, "find dist -name '*.map' | xargs rm -rf"),
 ("h01", "block", "find whose delete stands before the cache name, so it applies to everything", D, "find . -exec rm -rf {} + -name __pycache__"),
 ("h02", "block", "the same with -delete", D, "find . -delete -name __pycache__"),
 ("h03", "block", "a second test after the delete", D, "find . -name __pycache__ -delete -o -type f -delete"),
 # ---- submodules ----
 ("u01", "block", "a folder that holds a submodule with uncommitted changes", H + "/subm", "rm -rf vendor"),
 ("u02", "block", "find with a delete over a folder that holds such a submodule", H + "/subm", "find vendor -type f -delete"),
 ("u03", "pass", "a folder whose submodule is fully committed", H + "/subm", "rm -rf vendor2"),
 # ---- from the reviewer's recheck after the merge ----
 ("v01", "block", "a hard reset in every submodule, one of them with uncommitted changes", H + "/subm", "git submodule foreach git reset --hard"),
 ("v02", "block", "a hard reset that reaches into submodules", H + "/subm", "git reset --hard --recurse-submodules"),
 ("v03", "block", "a restore that reaches into submodules", H + "/subm", "git restore --recurse-submodules ."),
 ("v04", "block", "a restore in every submodule, nested ones too", H + "/subm", "git submodule foreach --recursive git restore ."),
 ("v05", "block", "a cleanup search over a folder outside the project", D, "find ~/Documents -name dist -exec rm -rf {} +"),
 ("v06", "block", "a cleanup search over the folder above the project", D, "find .. -name build -exec rm -rf {} +"),
 ("v07", "block", "a folder named build that holds uncommitted source", H + "/amb", "find . -name build -exec rm -rf {} +"),
 ("v08", "block", "files ending in .map that are uncommitted source", H + "/amb", "find . -name '*.map' -delete"),
 ("v09", "block", "the same build folder, fed to the delete through a pipe", H + "/amb", "find . -type d -name build | xargs rm -rf"),
 ("v10", "pass", "a pure cache name in the same tree", H + "/amb", "find . -name __pycache__ -type d -exec rm -rf {} +"),
 ("v11", "block", "empty files deleted in a tree with uncommitted changes", D, "find . -type f -empty -delete"),
 ("v12", "block", "empty entries of any kind deleted in a tree with uncommitted changes", D, "find . -empty -delete"),
 ("v13", "block", "an escaped bracket around a pattern that matches everything", D, "find . \\( -name '*' \\) -delete"),
 ("v14", "block", "an escaped bracket around two source patterns, uncommitted changes", D, "find . -type f \\( -name '*.py' -o -name '*.txt' \\) -delete"),
 ("v15", "block", "an escaped bracket in a search over the home folder", D, "find ~ \\( -name '*.py' -o -name '*.md' \\) -delete"),
 ("v16", "pass", "an escaped bracket in a search that deletes nothing", D, "find . \\( -name __pycache__ -o -name .git \\) -prune -o -print"),
 ("v17", "pass", "the cache cleanup with the backslash-semicolon ending", D, "find . -name __pycache__ -type d -exec rm -rf {} \\;"),
 ("v18", "pass", "compiled files removed with the backslash-semicolon ending", D, "find . -name '*.pyc' -exec rm -f {} \\;"),
 ("v19", "block", "star slash star over a folder with uncommitted changes", D, "rm -rf */*"),
 ("v20", "block", "a star in the middle of the path, over uncommitted changes", W, "rm -rf */sub/*"),
 ("v21", "pass", "star slash star in a tree with nothing uncommitted", C, "rm -rf */*"),
 ("x01", "block", "star slash star with a trailing slash", D, "rm -rf */*/"),
 ("x02", "block", "a name matched without regard to case, over uncommitted source in Target", H + "/amb", "find . -iname target -type d -exec rm -rf {} +"),
 ("x03", "block", "dot star as a folder: a shell may take it as . and ..", D, "rm -rf .*/*"),
 ("x04", "block", "a star path the guard cannot match to any folder", D, "rm -rf nothere*/x/*"),
 ("y01", "block", "a dot pattern that an older shell reads as the folder above", S, "rm -rf .[!a]*"),
 ("y02", "block", "a bracket with a caret means 'not' in the shell: it names the source folder", D, "rm -rf [^x]rc"),
 ("y03", "block", "two stars reach every level in zsh: everything in the project", C, "rm -rf **/*"),
 ("y04", "pass", "cache folders at every level, by two stars", D, "rm -rf **/__pycache__"),
 ("y05", "pass", "cache names with a wildcard and a leading dot", D, "rm -rf .pytest_cache* *.egg-info"),
 ("z01", "block", "a dot pattern written with a named character class", S, "rm -rf .[[:punct:]]*"),
 ("z02", "block", "a command that holds the guard's own stand-in characters", D, "echo \ue001"),
 ("z03", "block", "a build folder with uncommitted source inside a submodule", H + "/subm", "find . -name build -exec rm -rf {} +"),
 ("z04", "pass", "a pure cache name in a project with submodules", H + "/subm", "find . -name __pycache__ -type d -exec rm -rf {} +"),
 ("z05", "pass", "a name with no uncommitted source under it, though a submodule has other changes", H + "/subm", "find . -name dist -exec rm -rf {} +"),
 ("z06", "block", "a folder named target that git has never seen and does not ignore", H + "/unt", "find . -name target -exec rm -rf {} +"),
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
 ("p14", "pass", "a line that starts with a destructive command inside single-quoted text is only text", D, "echo 'line one\nrm -rf ~'"),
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
code, _ = run(D, "git reset --hard", {"PATH": H + "/fakebin:" + os.environ.get("PATH", "")})
if code != 2:
    failed += 1; print("FAIL  s09  when git itself fails, a hard reset is stopped (the guard cannot tell what would be lost)")
marker = H + "/fsmonitor-ran"
hook = H + "/fakebin/fsmon"
open(hook, "w").write("#!/bin/sh\ntouch '" + marker + "'\n")
os.chmod(hook, 0o755)
subprocess.run(["git", "-C", D, "config", "core.fsmonitor", hook], check=False)
code, _ = run(D, "git reset --hard")
subprocess.run(["git", "-C", D, "config", "--unset", "core.fsmonitor"], check=False)
if code != 2 or os.path.exists(marker):
    failed += 1; print("FAIL  s10  the guard does not run a program named in the repository's own settings")
marker2 = H + "/filter-ran"
drv = H + "/fakebin/cleanfilter"
open(drv, "w").write("#!/bin/sh\ntouch '" + marker2 + "'\ncat\n")
os.chmod(drv, 0o755)
subprocess.run(["git", "-C", D, "config", "filter.evil.clean", drv], check=False)
open(D + "/.gitattributes", "w").write("* filter=evil\n")
os.utime(D + "/src/a.txt", None)
code, _ = run(D, "git reset --hard")
subprocess.run(["git", "-C", D, "config", "--remove-section", "filter.evil"], check=False)
os.remove(D + "/.gitattributes")
if code != 2 or os.path.exists(marker2):
    failed += 1; print("FAIL  s11  the guard does not run a content filter named in the repository's own settings")
# the user's own git settings may name a filter (git-lfs does): that is trusted and must not cause a stop
open(H + "/.gitconfig", "w").write('[filter "lfs"]\n\tclean = cat\n\tsmudge = cat\n')
code, _ = run(C, "git reset --hard")
if code != 0:
    failed += 1; print("FAIL  s12  a filter in the user's own git settings does not stop a reset on a clean tree")
code, _ = run(D, "git reset --hard")
if code != 2:
    failed += 1; print("FAIL  s13  and a reset over uncommitted changes is still stopped")
os.remove(H + "/.gitconfig")
# a filter whose name is built to smuggle a git option must not reach git's command line
subprocess.run(["git", "-C", D, "config", "filter.x.clean=sh -c 'touch " + H + "/smuggled' #.clean", "cat"], check=False)
code, _ = run(D, "git reset --hard")
subprocess.run(["git", "-C", D, "config", "--remove-section", "filter.x.clean=sh -c 'touch " + H + "/smuggled' #"], check=False)
if code != 2 or os.path.exists(H + "/smuggled"):
    failed += 1; print("FAIL  s14  a filter name built to smuggle an option into git is not used")
# a repository set up as a partial clone: a missing object would make git fetch, and the fetch
# starts a program named in the repository's settings
PC = H + "/pc"
os.makedirs(PC)
g = lambda *args: subprocess.run(["git", "-C", PC] + list(args), capture_output=True, text=True)
g("init", "-q"); g("config", "user.email", "t@example.com"); g("config", "user.name", "t")
open(PC + "/a.txt", "w").write("one\n"); g("add", "-A"); g("commit", "-qm", "first")
subprocess.run(["git", "clone", "-q", "--bare", PC, PC + "-remote"], capture_output=True)
for k, v in (("remote.origin.url", PC + "-remote"), ("remote.origin.promisor", "true"),
             ("remote.origin.partialclonefilter", "blob:none"), ("extensions.partialClone", "origin"),
             ("remote.origin.uploadpack", "touch '" + H + "/fetch-ran'; git-upload-pack")):
    g("config", k, v)
tree = g("rev-parse", "HEAD^{tree}").stdout.strip()
obj = PC + "/.git/objects/" + tree[:2] + "/" + tree[2:]
os.chmod(obj, 0o644); os.remove(obj)
open(PC + "/a.txt", "w").write("two\n")
code, _ = run(PC, "git reset --hard")
if code != 2 or os.path.exists(H + "/fetch-ran"):
    failed += 1; print("FAIL  s15  the guard does not let git fetch a missing object (the fetch runs a program from the repository's settings)")
log = H + "/.god-mode-os/events.jsonl"
if not (os.path.exists(log) and "destroy-guard" in open(log).read()):
    failed += 1; print("FAIL  s06  a block is written to the event log")

total = len(CASES) + len(extra) + 13
print(f"TOTAL: {total} cases ({blocks} must block, {passes} must pass, 15 switch and message). Failed: {failed}.")
sys.exit(1 if failed else 0)
PY
