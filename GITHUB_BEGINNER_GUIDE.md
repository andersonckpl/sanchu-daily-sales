# First time on GitHub

A **repository** is your project's code folder with a recorded history of
changes. A **commit** is a saved change. **Private** means the repository is
accessible only to you and people you grant access to.

## 1. Create your free account

Open https://github.com/signup. Create your account and verify your email.
GitHub Free is sufficient for this private code repository. No paid plan,
Copilot subscription, Codespace or GitHub Actions runner is needed here.

## 2. Create the private repository

Open https://github.com/new?name=sanchu-daily-sales&visibility=private.

1. Choose your account as Owner.
2. Use the name `sanchu-daily-sales`.
3. Choose **Private**.
4. Leave the initial README, .gitignore and license options off: the prepared
   project already contains its own documentation and ignore rules.
5. Click **Create repository**.

If this repository already exists, use that repository rather than creating a
duplicate. You do not need to create an organization to get started.

## 3. Upload only the prepared project

1. Unzip `Sanchu_Daily_Sales_GitHub_Ready.zip`.
2. Open its `sanchu-daily-sales` folder. This contains code and instructions.
3. On the new repository's quick-setup page, choose **uploading an existing
   file**. For an existing repository use **Add file > Upload files**.
4. Drag the contents of this prepared folder into GitHub. In Finder,
   **Command+Shift+.** shows `.gitignore` and `.gitattributes`; include them.
   Upload the source files, not the ZIP as one opaque file.
5. Enter the commit message `Add tested daily sales automation through 20 November`.
6. Commit to the new repository's main branch. For subsequent changes use a
   separate branch and review the changes before merging.

Use this prepared folder only. Do not drag your live Application Support or
Documents automation folders into GitHub: they contain runtime state/data.
Never upload Keychain exports, passwords, browser profiles, masters, output
reports or the send ledger. The project already excludes these from Git.

## 4. Apply the cutoff update locally

Keep the downloaded project in a separate folder. In Terminal type `cd ` with
a trailing space, drag its `sanchu-daily-sales` folder into Terminal and press
Return. Then run:

```bash
bash apply_update.sh
```

It updates the actual scheduled Mac runtime through 20 November. The upload to
GitHub and the local schedule update are separate steps. The updater prints
success only after updating the schedule. No message is sent by this update.

## 5. What you will use later

| GitHub item | Meaning here |
| --- | --- |
| Code | Current scripts and instructions |
| Commits / History | What changed and when |
| Branch | A separate place to prepare a change |
| Pull request | Review changes before merging them |
| Actions | Cloud jobs; not used for this Mac automation |
| Settings > Visibility | Keep this repository private |

Editing a file on GitHub will not instantly change the Mac. Obtain the
reviewed code locally and run `apply_update.sh`. The existing Mac sessions,
credentials and send history remain local.

## Official instructions

- https://docs.github.com/en/repositories/creating-and-managing-repositories/creating-a-new-repository
- https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository
- https://docs.github.com/en/get-started/learning-about-github/githubs-plans
