# Contributing

How issues, branches, pull requests and merges work in this repo. The rules a session must not
break are in `CLAUDE.md`; releasing is in `RELEASING.md`.

## Tracker: GitHub Issues

Every fix, feature or chore is an issue. There is no `TODO.md`.

| Label | Meaning |
|---|---|
| `bug`, `feature`, `docs`, `chore` | the kind of work |
| `ready` | clear enough for a worker to start |
| `blocked` | waits on another issue or an outside event; say which in the issue |
| `needs-decision` | the user must choose first; the options are in the issue |
| `needs-hands-on` | only the user can judge it, in KiCad |

One milestone per version (`v0.2.0`, ...). New issues use the templates in `.github/ISSUE_TEMPLATE/`.

## Branches and pull requests (trunk flow)

`main` is the only long-lived branch. It is what every machine installs at session start, so it
must always pass the gate.

1. Branch name: `fix/<n>-slug`, `feat/<n>-slug`, `docs/<n>-slug` or `chore/<n>-slug` (`<n>` is the
   issue number; the slug is lower-case words joined by hyphens). The `pre-push` hook refuses other names.
2. Work in a worktree next to the live clone, never in the live clone:
   `git -C <live clone> worktree add ../kicad-fabspec-wt/<branch> -b <branch> origin/main`.
3. Gate, before every pull request: `tests/check.sh` and `python3 build-pcm.py` both pass.
4. Open the pull request into `main` with `gh pr create --title "<type>(<area>): <what changed>"`: the
   type is the branch prefix (`fix`, `feat`, `docs`, `chore`), the area (optional) is the part of the repo
   changed, and the squash merge makes the title the commit on `main`. The body has `Closes #n` and the
   gate output. Use `.github/pull_request_template.md`.
5. **Merge** is a squash merge: `gh pr merge --squash --delete-branch`. The owner has asked the master
   session to merge a pull request whose gate is green and which has no `needs-hands-on` label. Pull
   requests labelled `needs-hands-on` wait for the owner.
6. Never commit on `main`, never force-push, never `--no-verify`.

The local gate is the merge rule. CI runs only at release, when a `v*` tag is pushed
(`RELEASING.md`); branches, pull requests and `main` never trigger it.

## Hooks

The git hooks are the global ones; a clone needs no setup, and sets no `core.hooksPath` of its own
(a local one replaces the global hooks). They block restricted documents, secrets, a wrong author
identity and AI attribution lines (`Co-Authored-By`, session links) in a commit, and they refuse a
**direct push to `main`** (`main` changes only by a squash-merged pull request, merged on GitHub, then
`git pull` in the live clone) and a branch not named `<prefix>/<n>-slug`. Never `--no-verify`.

## How a session picks up work

1. The master lists `gh issue list -R rjridle/kicad-fabspec --label ready --state open` and gives one
   issue to one worker.
2. The worker adds a worktree at `../kicad-fabspec-wt/<branch>` from `origin/main`, runs the gate
   and pushes.
3. The worker opens a pull request with `gh pr create`. The body has `Closes #n` and the gate
   output, and it adds `needs-hands-on` if the change is visible in KiCad.
4. The master merges with `gh pr merge --squash --delete-branch` when the gate is green and the pull
   request has no `needs-hands-on` label.
5. The master runs `git -C <live clone> pull`. KiCad gets the change at the next run of the machine's
   install script (every session start).
6. Bugs found in hands-on review become new issues.
