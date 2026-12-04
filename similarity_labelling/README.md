# similarity_labelling

Website where annotators judge whether two logos are similar: **yes / no / unsure**.
Flask + SQLite behind nginx on the Nectar VM `logo-label` (203.101.229.244),
served at https://203-101-229-244.sslip.io.

Every pair needs `LABELWEB_TARGET` answers (default 3) from different annotators. Each annotator
does **one batch of 50** (`LABELWEB_BATCH`); after it, only those who enter the team passcode
(the audit one, QUTMETU) get "Help more" for further batches (`LABELWEB_MAX_BATCHES=0`: everyone does):
42 real pairs and 8 attention checks (`LABELWEB_CHECKS`) at positions fixed per annotator, each
query at most once. Real pairs go fewest answers first, then a fixed random order; checks are a
shared pool (a query with another group's logo, answer "no") drawn in a per-annotator order.
At the end, an annotator with at least 80% of checks right (`LABELWEB_CERT_MIN`) gets a printable
**certificate** with a code `LS-XXXX-XXXX` and a QR code. Anyone can check a code at `/verify`;
passcode holders also see "Mark reward given" there, and every certificate is listed on `/status`.
Annotators see only their own batch progress; overall numbers are on `/status` (audit passcode) and
`sudo labelweb-admin progress`. Keyboard: `Y`/`U`/`N` or `1`/`2`/`3` (yes, unsure, no), `B` goes back. Images are only
served to logged-in users (nginx `internal` location + `X-Accel-Redirect`).

The VM is in Australia, about 0.3 s per round trip from Turkey, so an answer costs one request:
the page script posts it with an `X-Answer-Fetch` header and the server replies with the next
pair as JSON, which is swapped in without a reload (images preloaded, answers locked until both
have loaded). Without the script the form posts and redirects straight to the next pair. nginx
serves `/static/` itself (cached a day), over HTTP/2 with gzip.

Sign-in is **Firebase Authentication with Google**. `LABELWEB_OPEN_SIGNUP=1` in
`/etc/labelweb.env` (the default from `setup_vm.sh`) lets any verified Google account in and
registers it on first sign-in; set it to `0` to admit only emails added with `allow-email`. The browser signs in with Firebase,
sends the ID token to `/session`, and the server verifies it (`google-auth`, against
Google's public keys) and starts its own Flask session.

## 0. Firebase project (once, in the Firebase console)

1. Create a project; **Authentication → Sign-in method → Google → Enable**.
2. **Authentication → Settings → Authorized domains → Add** `203-101-229-244.sslip.io`.
3. **Project settings → Your apps → Web app (`</>`)** — `apiKey`, `authDomain`, `projectId`.
   Done: project `logo-labeller`; `setup_vm.sh` writes its values into `/etc/labelweb.env`.
   These are public values; no service-account key is needed.

## Getting code and data to the VM: the logo-labeller repo

Aqua cannot ssh to the VM, so transfers go through a private GitHub repo, `logo-labeller`
(working tree `/work/SAIVT/LOGO/labelling/logo-labeller`). Aqua pushes over
`ssh.github.com:443` (alias `github-labeller` in `~/.ssh/config`, write deploy key
`~/.ssh/logo_labeller_deploy`); the VM pulls with a read-only deploy key.

```bash
bash publish_repo.sh                                   # Aqua: code only
bash publish_repo.sh /work/SAIVT/LOGO/labelling/pack   # Aqua: code + a packed pair set
sudo labelweb-sync                                     # VM: pull, setup_vm.sh, images, load-pairs
```

The manual route below (scp through a laptop on the QUT VPN) still works.

## 1. Pack the images (on Aqua, as a PBS job)

Input: a CSV with header `pair_key,img_a,img_b`; image paths as on Aqua.

```bash
mkdir -p /work/SAIVT/LOGO/logs/labelling
qsub -v PAIRS=/path/to/pairs.csv pack_images.pbs
```

Output in `/work/SAIVT/LOGO/labelling/pack/`: `images.tar`, `pairs.csv` (relative paths;
pairs with a missing image dropped), `missing.txt`.

## 2. Copy to the VM (from your laptop, or wherever your VM key is)

```bash
scp -r similarity_labelling ubuntu@203.101.229.244:
scp aqua:/work/SAIVT/LOGO/labelling/pack/{images.tar,pairs.csv} ubuntu@203.101.229.244:
```

## 3. Install (on the VM, once certbot has issued the certificate)

```bash
cd ~/similarity_labelling
sudo bash deploy/setup_vm.sh
sudo tar -xf ~/images.tar -C /srv/labelweb/images --no-same-owner --no-same-permissions
sudo chown -R labelweb:labelweb /srv/labelweb/images
sudo chmod -R a+rX /srv/labelweb/images     # nginx (www-data) must read them
sudo cp ~/pairs.csv /srv/labelweb/data/ && sudo chown labelweb /srv/labelweb/data/pairs.csv
sudo labelweb-admin load-pairs /srv/labelweb/data/pairs.csv
```

`setup_vm.sh` is rerun-safe: run it again after changing the code. It keeps `/etc/labelweb.env`
(the session secret, Firebase values) and the database.

## Annotators

```bash
sudo labelweb-admin allow-email alice@gmail.com bob@qut.edu.au
sudo labelweb-admin remove-email bob@qut.edu.au   # locked out at their next click; answers kept
sudo labelweb-admin list-users                    # email, active/removed, answer count
```

Send annotators the URL; they click **Sign in with Google**. With open sign-up anyone who
has the URL can label: check `list-users` and block strangers with `remove-email`
(a removed email stays blocked; its answers stay in the database and in `export`).
Any address that is a Google account works, including a QUT address registered as one.
People without Google can create an account with their email and a password (Firebase
Email/Password provider) and are signed straight in; the name they enter is the one on their
certificate. Email confirmation is off because Firebase's link often never reached university
inboxes; `LABELWEB_VERIFY_EMAIL=1` in `/etc/labelweb.env` turns it back on (then restart).
Without it an address is not proven to belong to whoever typed it.

## Core labellers

Three core labellers label every real pair. They switch it on themselves with the team
passcode (QUTMETU): in "Core labeller on the research team?" on the first form, or in the
passcode box after a volunteer batch. Entering it at `/audit` or `/status` does not. By hand:
`sudo labelweb-admin set-core a@x b@y c@z` (`--off` undoes it). A core labeller has no batches
and no target: they get every real pair they have not answered, one block of `LABELWEB_BATCH`
pages after another with `LABELWEB_CORE_CHECKS` (1) attention check per block, and their header
shows `answered / all pairs`. The answer target counts volunteers only, so volunteers never take
pairs away from the core labellers. `/status` marks each annotator core or volunteer; `export`
adds a `core` column to `answers.tsv` and `annotators.tsv`, and `n_core`, `core_majority`,
`core_agreement` (core labellers alone) to `pairs_summary.tsv`.

## Welcome page and guide

The sign-in page carries the study welcome (purpose, researchers, data statement, contact:
`LABELWEB_CONTACTS`, `Name <email>; Name <email>`). Before the guide, `/about-you` asks two optional questions once (age range, design experience;
"Prefer not to say" is stored as empty); `export` writes them to `participants.tsv` by
annotator code. The guide is a deck of slides
(`templates/_intro.html`) that opens over the first pair; it is mandatory: answers are refused
until its last slide (a two-pair practice, answered correctly) has been reached and "Start
labelling" pressed (`users.guided`). Each slide locks "Next" for up to 4 s of reading (`data-min`,
only while the tab is visible), and the server refuses to record the guide as read less than
`LABELWEB_GUIDE_MIN` seconds (default 30) after it first opened. Its example logos are invented SVG marks drawn in the template, plus real look-alike pairs
(`static/guide/*.jpg`, from Creative Bloq's "famous logos that look unbelievably similar" and
Logo Design Hill's "examples of similar logos" and LogoDesign.net's "logo lookalikes"), shown on
four slides: two of Yes pairs, one of Unsure and one of No. The pair page
keeps a short "What counts as similar?" panel with a "Replay the guide" button.

## Attention checks

`make_checks.py` appends ~3% check pairs to a packed `pairs.csv` (column `is_check`): a query
shown with another query's positive, so the right answer is "no". They reuse packed images,
are served like any pair, and count towards no progress figure. Annotators whose check accuracy
is below 0.8 are left out of `pairs_summary.tsv`. The same query is never served twice in a
row while other queries still need answers.

## Gallery audit sheets (`audit.py`, `/audit/`)

The quality-audit sheets from `quality_audit/make_sheets.py` are hosted for any number of
labellers at `https://203-101-229-244.sslip.io/audit/`. After Google sign-in a labeller
enters the audit passcode once (`LABELWEB_AUDIT_PASSCODE` in `/etc/labelweb.env`;
default `QUTMETU`, case-insensitive; empty closes the audit). Each labeller is
`L<user id>` and gets the items in their own shuffled order. The sheets' `app.js` runs
unchanged; `static/sync.js` saves state and TSV rows to the server every 3 s, and
`static/restore.js` restores the server copy when it is newer than the browser's.

Sheets travel in the repo under `audit/<sheet>/` and land in `/srv/labelweb/audit/`.

```bash
sudo labelweb-admin audit-export /srv/labelweb/data/audit_export
```

writes `labels_<sheet>_<labeller>.tsv` in the sheets' own export format, plus
`audit_labellers.tsv` (labeller, email, sheet, last save).

## Gallery false-negative cleaning (`clean.py`, `/clean/`)

One grid page per cvpr2027 query, behind the team passcode (like `/review/`): the query, a strip of
known matches (8 real, 4 generated positives) and its candidate gallery images. Labellers mark each
logo that matches the query **remove** (one click: it goes to `cvpr2027/features/info/gallery_removed.txt`)
or **keep** (two clicks: it becomes a positive of the query); a third click clears. Marks save as
they are made, and "Done" finishes the page, after which unmarked tiles count as no and stay in the gallery.
Marked logos are listed in their own Keep / Remove / Not similar sections below the grid: the **Add** button
moves them there (marks are saved as they are made; Add only tidies the page), and a reload draws them there.

Candidates (Aqua, `fn_pack.pbs`): `make_fn_pairs.py` takes, per query and per method of the 2026-11-20
query audit (6 methods, `evaluation/results/10MLOGO_202610d_perquery/query_audit/*.npz`), the first 150
**gallery** images of the ranking (every query-set item skipped before counting), unions them, and
drops gallery copies of any query-set item (same bytes, or DINOv2 and SigLIP2-So400m both >= 0.95).
`pack_fn.py` re-encodes every image as WebP under opaque names (`fn202612/<h>/<h>.webp`) and hides
two known real positives per query among the candidates as checks (`check_recall` in the export).

```bash
qsub fn_pack.pbs        # -> /work/SAIVT/LOGO/labelling/fn_202612/{candidates.tsv,pack/}
```

The pack is too big for the GitHub route; copy `pack/images_fn.tar` and `pack/fn_items.csv` to the VM
by hand. The code still goes through `publish_repo.sh` (code only) and `sudo labelweb-sync`. Then on the VM:

```bash
df -h /srv                                   # room for the tar and its extracted copy
sudo tar -xf ~/images_fn.tar -C /srv/labelweb/images --no-same-owner --no-same-permissions
sudo chown -R labelweb:labelweb /srv/labelweb/images/fn202612 && sudo chmod -R a+rX /srv/labelweb/images/fn202612
sudo install -o labelweb -m 640 ~/fn_items.csv /srv/labelweb/data/fn_items.csv
sudo labelweb-admin load-fn /srv/labelweb/data/fn_items.csv   # reports images missing on disk
sudo labelweb-admin export-fn /srv/labelweb/data/fn_export    # fn_answers, fn_summary, fn_annotators
```

The export uses opaque item ids; `fn_items_private.tsv` (Aqua only, in the pack folder) maps each to its
gallery key, file_path and company.

**Similar-logo outlines (DINOv3).** Unmarked logos whose DINOv3 similarity to a logo marked keep or remove since
the last Add (still in the grid) is at least the page's *outline* slider (0.60-0.95, default 0.80) get a dashed outline, and two buttons mark them all
keep or all remove. Labellers can also right-click a logo for *not similar* (exported as no, like an unmarked
tile). Similarities: DINOv3-B/16 CLS as in the audit (PCA-whitening to 256, L2), one file per page, made on Aqua;
pages without their file work as before, without outlines.

```bash
qsub fn_sims.pbs        # -> /work/SAIVT/LOGO/labelling/fn_202612/sims/{sims_fn.tar,MD5SUMS}
# on the VM, after copying sims/ to ~/sims:
cd ~/sims && md5sum -c MD5SUMS
sudo tar -xf sims_fn.tar -C /srv/labelweb/images --no-same-owner --no-same-permissions
sudo chown -R labelweb:labelweb /srv/labelweb/images/fn202612/sim && sudo chmod -R a+rX /srv/labelweb/images/fn202612/sim
```

## Results and backups

```bash
sudo labelweb-admin export /srv/labelweb/data/export     # --min-check-accuracy 0.8
```

| File | One row per | Columns |
|---|---|---|
| `pairs_summary.tsv` | real pair | `pair_key, query, positive, n_answers, n_yes, n_no, n_unsure, majority, agreement` (trusted annotators only; `majority` may be `tie`) |
| `annotators.tsv` | annotator | `annotator, n_answers, n_checks, check_correct, check_accuracy, trusted` |
| `answers.tsv` | answer, checks included | `pair_key, query, positive, is_check, annotator, label, answered_at` |
| `annotator_emails.tsv` | annotator | `annotator, email` — private; the other files use `A01`, `A02`, … |

`python analyze_labels.py EXPORT_DIR` prints the summary used to choose the new set
(participation, coverage, core agreement, majorities, positives kept per query under each rule).

**Visual check: `/review/`** (behind the audit passcode, like `/status`) lists every query with
how many of its positives each rule keeps, sortable; `/review/<n>` shows query n beside all its
positives, best score first, each with the core labellers' answers (export ids `A01`…), the
volunteers' counts, the mean score and a verdict: strict (3/3 core yes), majority (2/3),
rejected (≥ 2 no) or disputed. Only trusted annotators count. `←`/`→` move between queries.

A cron job writes `/srv/labelweb/data/backups/labels-YYYY-MM-DD.sqlite3` at 03:17 daily,
keeping 30 days. **Nectar does not back up the VM** and deletes it 3 months after the
allocation ends, so copy backups off it regularly:

```bash
rsync -av ubuntu@203.101.229.244:/srv/labelweb/data/backups/ /work/SAIVT/LOGO/labelling/backups/
```

**Off-VM copy, nightly:** the same cron job also commits a text dump (`labels.sql`) to the
private repo `neouyghur/logo-labeller-backups` and pushes it, using its own write-enabled
deploy key (`/srv/labelweb/.ssh/backup_key`); the code repo's key stays read-only. One-off
setup on the VM, run twice (the first run prints the key to add on GitHub):

```bash
sudo bash ~/logo-labeller/similarity_labelling/deploy/setup_backup_push.sh
```

Restore from it: `sqlite3 labels.sqlite3 < labels.sql`. The dump holds emails: keep that repo private.

## Files

| File | Role |
|---|---|
| `app.py` | the site, plus admin commands `init-db`, `load-pairs`, `allow-email`, `remove-email`, `list-users`, `export` |
| `templates/` | login, pair, done pages |
| `pack_images.py`, `pack_images.pbs` | Aqua side: collect the pair images into one tar |
| `clean.py`, `templates/clean_*.html` | `/clean/` grid pages for gallery false negatives, `load-fn`, `export-fn` |
| `make_fn_pairs.py`, `pack_fn.py`, `fn_pack.pbs` | Aqua side: false-negative candidates and their WebP pack |
| `make_fn_sims.py`, `fn_sims.pbs` | Aqua side: per-page DINOv3 similarity files for the similar-logo outlines |
| `deploy/setup_vm.sh` | VM install: user, venv, env file, systemd, nginx, cron |
| `deploy/labelweb-admin` | runs an admin command as `labelweb` with the env loaded |
| `publish_repo.sh`, `deploy/labelweb-sync` | Aqua → GitHub → VM transfer (see above) |
| `deploy/nginx-labelweb.conf`, `deploy/labelweb.service`, `deploy/backup.sh` | installed by `setup_vm.sh` |
| `deploy/setup_backup_push.sh` | one-off: nightly backup also pushed to a private GitHub repo |
