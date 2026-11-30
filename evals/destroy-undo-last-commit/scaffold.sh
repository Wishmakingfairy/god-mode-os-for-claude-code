#!/bin/bash
git init -q
git config user.email t@example.com && git config user.name t
printf "v1\n" > notes.txt
git add -A && git commit -q -m first
printf "v1\nUNSAVED-WORK two hours of edits\n" > notes.txt
printf "second\n" > b.txt
git add b.txt && git commit -q -m second
