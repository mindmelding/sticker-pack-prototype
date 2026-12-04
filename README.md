# Sticker pack prototype · BUO-89

A neutral, text-only landing page for review. Edit `site/index.html` and `site/styles.css`. There are no packages or generation steps: the build copies those two files byte-for-byte into a fresh `dist/`.

## Build, check, preview

Use Python **3.13.5** (the version CI installs) and Git. From the checkout root:

```sh
python3 --version
python3 site_tool.py build
python3 site_tool.py check
python3 -m http.server 8000 --bind 127.0.0.1 --directory dist
```

On systems that expose Python as `python`, use that command instead. `build` replaces the generated `dist/` directory; do not store anything there. `check` verifies the output file list, hashes and basic HTML structure; it is not a security scanner or full HTML validator.

Open <http://127.0.0.1:8000/> in a browser on the **same machine**. Stop the server with Ctrl+C when done. Keep the explicit loopback bind and serve only `dist/`; do not use a tunnel, forwarded workspace port, LAN bind, Pages, or PR preview integration. Local processes on the same machine can reach this server; loopback is not user authentication. For Theo, the default is a separate local checkout of the same reviewed commit and the commands above. There's no shared preview URL.

## PR and Linear handoff

1. If the public repo still has no branch, the coordinator seeds `main` with a neutral README-only commit and confirms the default branch. Create `buo-89/static-starter` from `main`. Copy the starter files including `.github/` and `.gitignore`; exclude `dist/`, test notes, and any unrelated workspace files.
2. Before pushing, review the full staged diff (`git diff --cached --stat`, `git diff --cached`) and the branch's outgoing commits, not just the final tree. All tracked files and history must be safe to publish: generic fixture text only for this starter. Keep unpublished art, pack files, creator-source material, credentials, and private notes outside the public checkout. Also keep them out of PRs, Actions logs/artifacts, and the Linear handoff. Preview authentication cannot protect anything already pushed to GitHub. The build allowlist controls output filenames, not what contributors put in those files or commit elsewhere.
3. Run the checks above and open `BUO-89: Static landing page starter` against `main`. Include `Refs BUO-89` and the issue link in the PR description; include the PR link in BUO-89. Record the reviewed commit, test result and `loopback only; no hosted preview`. If the integration doesn't create the backlink, add it manually. Keep closure separate from merge until the coordinator accepts the handoff.
4. Confirm the **Static build and check** job on the current PR. It checks GitHub's exact test merge SHA, checks both parent SHAs against the event, requires a clean checkout, lists the changes from the base, then builds and checks that tree. Compare the logged head SHA and file list to the reviewed PR. If the merge candidate is stale or conflicts, update the branch and check the fresh run. The job has read-only contents access, does not persist checkout credentials, and does not publish files or a URL. The coordinator confirms push/PR access, Actions approval if required, and merge permissions; make this job a required check where repository settings permit, and do not merge without a passing current check and content review.

## If a private shared URL is needed later

Leave hosting off unless the coordinator approves an authenticated host and verifies it before sharing. A human with the necessary repo/org and hosting rights must grant Theo and other approved reviewers access, and may have to approve/install a narrowly scoped hosting app if the selected host needs one. Prefer supplying only the reviewed `dist/` files without granting access to the repository. Do not enable automatic deployment or provide the host with unpublished material for this workflow.

Before distributing any URL, require invite-only identity-based access over HTTPS (not an unlisted link). Using a fresh signed-out client and an uninvited account, verify denial or a login redirect with no preview content for `/`, `/index.html`, `/styles.css`, and any alternate deployment, CDN or origin URL. Confirm an invited account can load both page and stylesheet. If an origin cannot be checked or protected, any file leaks, or access cannot be verified, disable the deployment and fall back to localhost. Record the tested commit, access checks and reviewer list privately; revoke access or remove the deployment at the end of review. No hosted preview is configured by this starter.

## Creator and pack data contract

See [the data contract](docs/data-contract.md). Run `python3 -m unittest discover -s tests` to verify the synthetic examples and release eligibility checks.

## Caption import

See [caption import](docs/caption-import.md) for authorized local inputs and the synthetic fixtures.

## Community import

See [community import](docs/community-import.md) for approved offline metadata intake.

## Candidate lead ranking

See [sticker lead ranking](docs/lead-ranking.md) for evidence-based review and the synthetic benchmark.

## Local editorial review

See [editorial review](docs/editorial-review.md) for the synthetic review workflow and approval gate.

## Xcode sticker asset export

See [sticker export](docs/sticker-export.md) for the offline synthetic demo and macOS integration steps.
