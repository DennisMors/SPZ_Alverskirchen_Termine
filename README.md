# Spielmannszug Alverskirchen – Termine

Every day a GitHub Action reads the Google Calendar, draws the timetable and
publishes a web page with the current sheet and the last 9 different versions:

    https://<github-name>.github.io/<repo-name>/              page with all versions
    https://<github-name>.github.io/<repo-name>/latest.png    always the current image

## Files

| File | What it is |
|---|---|
| `spz_termine.py` | all the logic (calendar, new/changed events, PDF/PNG) |
| `github_update.py` | daily run on GitHub: keeps the versions, writes the web page. **Options at the top.** |
| `.github/workflows/update.yml` | when GitHub runs it (daily 05:17 winter / 06:17 summer time) |
| `requirements.txt` | Python packages for GitHub |
| `spz_termine.ipynb` | for running it on your own PC (optional, not used by GitHub) |

## Setup (only in the browser, no Git needed)

1. **Create the repository:** on github.com click **New repository**, choose a name
   (e.g. `spz-termine`), select **Public**, tick **Add a README file**, then **Create repository**.
2. **Upload the files:** **Add file → Upload files**, drag in `spz_termine.py`,
   `github_update.py`, `requirements.txt` (and this README, the notebook if you like),
   then **Commit changes**.
3. **Add the workflow:** **Add file → Create new file**, type the name
   `.github/workflows/update.yml` (the slashes create the folders), paste the content
   of `update.yml`, **Commit changes**.
4. **First run:** tab **Actions** → **Termine aktualisieren** → **Run workflow**.
   After about a minute it should show a green tick. This creates the `gh-pages` branch.
5. **Switch on the page:** **Settings → Pages** → *Source*: **Deploy from a branch**,
   branch **gh-pages**, folder **/ (root)**, **Save**. After 1–2 minutes the page is at
   `https://<github-name>.github.io/<repo-name>/` (also shown on that settings page).

From then on it runs by itself every day. For an update right away (e.g. after a
calendar change): **Actions → Termine aktualisieren → Run workflow**, also possible
in the GitHub app on the phone.

## Changing options

Edit `github_update.py` on github.com (pencil icon): compare days, how "new" is decided,
location aliases, number of kept versions, `SAME_IF` (what counts as an unchanged
timetable). The time of day is the `cron` line in `update.yml` (in UTC).

## If something goes wrong

* **Red cross in Actions:** click the run to see the error message.
* **"Permission denied" when pushing:** Settings → Actions → General → *Workflow
  permissions* → **Read and write permissions** → Save.
* **Page shows an old image:** GitHub caches the page for up to 10 minutes; reload later.
* GitHub sends an e-mail if a scheduled run fails or if the daily run was ever
  switched off; one click on **Enable workflow** in the Actions tab turns it back on.
