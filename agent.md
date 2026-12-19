# AGENTS.md

## Boundaries

### execute without ask 
- read file, running test live, and build lokal
- update file still on scope taks
- give small documentation on code have you changes it so developer can easy read

### ask first before execute
- `git push` ask first before push it anything on branch anything
- create new branch / merge pull request
- add, remove and upgrade dependency
- change database or create new database / new table
- change config for CI/CD, Docker, or Deployment
- cross module change 

### do not do it
- `git push --force`, `git reset --hard`, or rewrite history
- running `rm -rf` outside scope project
- 
## Git
- Only commit when requested. Commit message format: `type: brief description` (feat, fix, docs, refactor).
- Never push automatically. Always wait for explicit approval.

## Workflow
1. For non-trivial tasks, outline a brief plan before modifying any code.
2. If anything is ambiguous, ask—do not guess.
3. Once finished, provide a summary: which files were changed, the reasoning behind the changes, and how to verify them.
4. If you encounter bugs or issues outside the current scope, report them; do not fix them silently.