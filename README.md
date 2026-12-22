# Tennis Ledger — autonomous X bot (setup guide)

Posts original, link-free tennis content to @TennisLedger. It is **news-triggered**:
it polls the tennis news feed often and posts only when a genuinely new, noteworthy
headline appears (nothing new = no post). Uses the Claude API to write, and the X
API (OAuth 2.0) to post.

```
headlines (Google News RSS)  ->  Claude API writes a post  ->  X API posts it
```

**Cost:** X API is pay-per-use — no free tier, no subscription. Posting is
**$0.015 per post** (a post *with a link* is $0.200, which is why the bot stays
link-free). At ~3 posts/day that's about **$1.35/month**. The bot reads no X data,
so there are no read charges. Claude API adds a few cents/month.

Follow the parts in order. ☐ = tick as you go.

---

## Part 1 — X Developer Console

Do this at **console.x.com**, logged in as the **@TennisLedger** account.

☐ **1.1 Connect a plan.** On your app page, next to "API access: Not connected",
click **Manage** → under **Pay Per Use** click **Connect · Production**.
(Ignore Development/Staging, Ads, Enterprise, Community Notes.)

☐ **1.2 Add credits.** Left sidebar → **Billing → Credits** → add a small amount
(e.g. $5). Credits are consumed per request.

☐ **1.3 Set a spending limit** (safety net). In the same billing/usage area, set a
max spend per cycle (e.g. $5/month). Requests are blocked past the cap until the
next cycle.

☐ **1.4 Enable OAuth 2.0.** App → **Settings → User authentication settings**:
  - **Type of App:** `Web App, Automated App or Bot (Confidential client)`
  - **App permissions:** `Read and Write`
  - **Callback URI / Redirect URL:** paste exactly `http://localhost:8080/callback`
  - **Website URL:** any valid URL (e.g. your X profile link)
  - **Save.**

☐ **1.5 Copy your keys.** After saving you'll see a **Client ID** and **Client
Secret**. Copy both now (the secret is shown once). These are the only X keys the
bot needs.

---

## Part 2 — Claude API key

☐ **2.1** Go to **console.anthropic.com → API Keys → Create Key.** Copy it.
☐ **2.2** Add a little billing credit to the Anthropic account.

---

## Part 3 — Authorize the bot (one time, on your computer)

Run these in a terminal, in the unzipped `tennis_x_bot` folder.

☐ **3.1 Install:**
```bash
pip install -r requirements.txt
```

☐ **3.2 Set your keys** (paste the values from Part 1 and 2):
```bash
export X_CLIENT_ID="paste_client_id"
export X_CLIENT_SECRET="paste_client_secret"
export ANTHROPIC_API_KEY="paste_anthropic_key"
```

☐ **3.3 Authorize** (do this in the browser logged in as @TennisLedger):
```bash
python authorize.py
```
- It prints a URL. Open it, click **Authorize app**.
- Your browser jumps to `http://localhost:8080/callback...` and shows a
  "can't connect" page — that's expected.
- Copy the **full address** from the browser's address bar, paste it back into the
  terminal, press Enter.
- You should see `Saved tokens.json`. ✅ Keep `tokens.json` private.

---

## Part 4 — Test before going live

☐ **4.1 Dry run** (drafts and prints a post, does NOT post):
```bash
DRY_RUN=1 python post_to_x.py
```
Run it a few times, tune the voice if you like (see Tuning).

☐ **4.2 Post one for real:**
```bash
python post_to_x.py
```
It prints the live tweet link. Check it on the account.

---

## Part 5 — Run it on a schedule (news-triggered)

The bot is meant to run **often** (every ~20 min) and decide for itself whether
there's news worth posting. It won't spam: a cooldown (`MIN_MINUTES_BETWEEN_POSTS`,
default 45) and a daily cap (`MAX_POSTS_PER_DAY`, default 8) limit how much it posts.
On its very first run it will post once about the current top story, then stay quiet
until genuinely new news appears.

Pick ONE host.

### Option A — your own always-on machine (simplest, most reliable)
`tokens.json` lives next to the script and refreshes itself. Add a cron job
(`crontab -e`), running every 20 minutes:
```cron
*/20 * * * *  cd /full/path/to/tennis_x_bot && X_CLIENT_ID=... X_CLIENT_SECRET=... ANTHROPIC_API_KEY=... /usr/bin/python3 post_to_x.py >> bot.log 2>&1
```
Best if the machine is on most of the day (a laptop that sleeps will just miss
checks while asleep — not harmful, just less timely).

### Option B — GitHub Actions (free, no server to own)
1. Push this folder to a GitHub repo. **Use a _public_ repo** — polling every 20 min
   is ~2,100 runs/month, which exceeds the free Actions minutes on a *private* repo
   but is unlimited on a public one. Your secrets live in Actions secrets, not in the
   code, so a public repo is safe. (Just don't commit `tokens.json` or `.env`.)
2. Repo → **Settings → Secrets and variables → Actions → New repository secret**, add:
   - `X_CLIENT_ID`, `X_CLIENT_SECRET`, `ANTHROPIC_API_KEY`
   - `X_REFRESH_TOKEN_SEED` = the `refresh_token` value inside your local `tokens.json`
3. The workflow (`.github/workflows/tennis-bot.yml`) runs every 20 min and keeps the
   rotating token + state in the Actions cache. Trigger a manual run from the
   **Actions** tab to test. (GitHub sometimes delays scheduled runs by a few minutes
   under load — normal.)

> **Why the seed secret:** X refresh tokens are single-use and rotate on every
> refresh, so the cached `tokens.json` is the source of truth. If the cache is ever
> cleared, re-run `authorize.py` locally and update `X_REFRESH_TOKEN_SEED`.

---

## Tuning
- **Post frequency:** the cron line, or the `cron:` entries in the workflow (UTC there).
- **Topic focus:** set `TENNIS_NEWS_QUERY` (e.g. `"ATP Alcaraz Sinner"`).
- **Voice/rules:** edit `SYSTEM_PROMPT` near the top of `post_to_x.py`.
- **Cheaper model:** set `CLAUDE_MODEL=claude-haiku-5-5`.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `tokens.json not found` | Run `authorize.py` (Part 3) first |
| `token refresh failed` | Refresh token revoked/expired → re-run `authorize.py` |
| `403 Forbidden` on post | App permissions must be **Read and Write**, and you must have authorized *after* setting that; scopes must include `tweet.write` |
| `429` | Rate limit or your spending cap was hit → wait for the next cycle |
| Duplicate-content skip | Normal — the bot won't repeat a recent post |
| Nothing posts but no error | Check it's not a `DRY_RUN=1` left in your environment |

## Files
- `authorize.py` — one-time OAuth 2.0 authorization → creates `tokens.json`
- `post_to_x.py` — the bot (news → Claude draft → post → dedup)
- `.env.example` — the environment variables it reads
- `.github/workflows/tennis-bot.yml` — the GitHub Actions schedule
- `requirements.txt` — Python dependencies
