# Version control with Git and GitHub

This folder is already a Git repository with the project history (one commit per development stage).

## First time: put it on GitHub
1. Create a free account at <https://github.com> and click **New repository**. Name it `daily-update-bot`.
   Choose **Private** (company code), leave "Add a README" **unticked**, click **Create**.
2. In the VS Code terminal, inside the project folder:
```bash
git status                                  # should say "nothing to commit"
git remote add origin https://github.com/<your-user>/daily-update-bot.git
git branch -M main
git push -u origin main
```
GitHub asks you to sign in (use the browser sign-in or a personal access token).
3. Open the repository page: your files and the commit history are there, and the **Actions** tab runs the tests automatically
   (`.github/workflows/tests.yml`).

## Every day
```bash
git status                       # what changed?
git add -A
git commit -m "Short description of the change"
git push
```
VS Code also has this built in: the **Source Control** icon (left bar) → write a message → ✓ Commit → Sync.

## Rules that protect you
* **Never commit `.env`** (tokens, passwords). It is listed in `.gitignore`. Check with `git status` before committing.
* If a token was ever committed or pasted somewhere public: **revoke it in Slack** (regenerate the token) immediately. Deleting the commit is not enough.
* Do not commit the database (`data/*.db`) or `logs/`: they contain employee information (also in `.gitignore`).
* Work on a branch for bigger changes: `git switch -c my-feature`, push it, open a **Pull Request** on GitHub, let the tests run, then merge.

## Useful commands
| Goal | Command |
|---|---|
| See history | `git log --oneline` |
| See what changed | `git diff` |
| Undo local edits to one file | `git restore path/to/file` |
| Mark a release | `git tag v1.0.1 && git push --tags` |
