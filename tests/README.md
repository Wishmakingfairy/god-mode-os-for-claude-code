# Tests

Five case files run the real hooks against small made-up inputs in a throwaway home folder.
Nothing on your machine is touched. Each prints one line per case and exits 1 on any failure.

| File | What it proves | Cases |
|---|---|---|
| `install-guard-cases.sh` | Reading or naming a protected path passes; writing, moving or deleting one is blocked | 298 |
| `stop-validator-cases.sh` | Unbacked file and number claims are blocked, the opt-in "tests pass" check works; honest replies pass | 38 |
| `hooks-cases.sh` | session-retro, push-gate, dash-guard, folder rule and the plugin wiring behave as documented | 61 |
| `destroy-guard-cases.sh` | Destructive shell commands are blocked; build-folder deletes, single files and ordinary git commands pass | 157 |
| `memory-cases.sh` | The session state is saved outside the project, holds the thread, and is given back only to the same folder | 33 |

```bash
bash tests/install-guard-cases.sh
bash tests/stop-validator-cases.sh
bash tests/hooks-cases.sh
bash tests/destroy-guard-cases.sh
bash tests/memory-cases.sh
```

CI runs `smoke.sh`, `shellcheck` and the install dry run on Linux and macOS. The five case files are not in CI yet and have run on macOS only.
