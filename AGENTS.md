# Project rules

## File access

- Only access files inside this project folder
  (`C:\Users\dushe\OneDrive\Desktop\smrvt\opencodeProjects\parseHockeyData`).
- Never read, write, create, or edit files outside it — no absolute paths
  elsewhere, no `..` traversal, no temp/worktree directories elsewhere.
- If a task seems to need an outside file, ask the user instead of reaching for it.
- Note: shell commands inherit the user's full filesystem rights, so keep
  command file paths relative to this folder.

## Shell commands

- Ask before running any shell command, and explain what it does and why.
- Git is pre-approved: `git status`, `git diff`, `git log`, `git show`,
  `git add`, `git commit`, `git branch`, `git checkout`, `git stash`, etc.
- Python is pre-approved: `python <script>.py`, `python -c "..."`, `py ...`,
  `python3 ...` — run parsing scripts freely.
- Never run `git push` or any other push without explicit user approval.
- No destructive commands (delete branches, reset --hard, clean -fd) without
  asking first.

## Enforcement

These rules are configured in `opencode.jsonc`:

- `external_directory *` → deny (no access outside the project folder)
- `shell *` → ask (approve every command)
- `shell git *` → allow (git without prompting)
- `shell python *`, `py *`, `python3 *` → allow (scripts without prompting)
- `shell *push*` → ask (pushes always need approval)
