# Tempe Apartment Price Monitor (FREE)

Tracks **4x4 / 4 bed 4 bath (or closest equivalent)** pricing and specials for Tempe student housing using **Playwright (headless Chromium)** and sends change alerts to a **Discord Webhook**.

Target properties (editable): Park Place Tempe, UH Tempe, Canvas Tempe, Apollo Tempe, Vertex Tempe, Nine20 Tempe, Union Tempe, The Carmin.

## What it alerts on

- **Price drop** (always)
- **Significant price change** (up or down, default \(\ge\) $50 — configurable)
- **New promo/special text** (only if it’s new vs last run)

It saves last-seen results in `state.json` to avoid duplicate spam.

## Files

- `monitor.py`: main runner (loads config, runs scrapes, compares state, sends alerts)
- `scraper.py`: Playwright scraping + fallbacks
- `notifier.py`: Discord webhook messages
- `config.json`: properties + promo keywords + webhook
- `state.json`: last seen data (auto-updated)

## Setup (Windows)

### 1) Install Python 3.11+

- Download from [python.org](https://www.python.org/downloads/)
- During install, check **“Add Python to PATH”**

### 2) Install dependencies

Open PowerShell in this folder (`c:\\Users\\uppal\\projects\\apartments`) and run:

```bash
pip install -r requirements.txt
```

### 3) Install Playwright browsers

```bash
playwright install
```

## Create a Discord webhook (no bot needed)

1. In Discord, go to your server → a channel → **Edit Channel**
2. **Integrations** → **Webhooks** → **New Webhook**
3. Copy the webhook URL

Paste it into `config.json`:

- `discord_webhook_url`: `"https://discord.com/api/webhooks/...."`

## Run manually

```bash
python monitor.py
```

On the first run, it mostly “learns” the initial state (no alerts unless it finds a promo and your previous promo was empty).

## Schedule it every 15 minutes (Windows Task Scheduler)

1. Press `Win + R`, type `taskschd.msc`, press Enter
2. Click **Create Basic Task**
3. Name it: `Apartment Monitor`
4. Trigger: **Daily**
   - Then click **Repeat task every:** `15 minutes`
   - For a duration of: `Indefinitely`
5. Action: **Start a program**
   - **Program/script**: `python`
   - **Add arguments**: `monitor.py`
   - **Start in**: `c:\\Users\\uppal\\projects\\apartments`
6. Finish

Tip: In the task’s **Properties**, you can enable:
- “Run whether user is logged on or not”
- “Run with highest privileges” (sometimes helps with browser automation)

## Run in the cloud for free (checks every 4 hours)

You can run this for free on **GitHub Actions** (no server to manage). It will run on a schedule (**every 4 hours**) and send Discord alerts via a secret.

### 1) Put this project on GitHub

- Create a new GitHub repository
- Upload/commit these files (the whole `apartments` folder contents)

### 2) Add your Discord webhook as a GitHub secret

In your GitHub repo:

- **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
- Name: `DISCORD_WEBHOOK_URL`
- Value: paste your webhook URL

### 3) Enable the workflow

This project includes `.github/workflows/monitor.yml`, which runs:

- on a schedule: **every 4 hours**
- manually: **Actions → Apartment Monitor → Run workflow**

Notes:
- GitHub scheduling is **best-effort** (it may be delayed a bit).
- The webhook is read from the secret `DISCORD_WEBHOOK_URL` (recommended). For local runs, you can also set `discord_webhook_url` in `config.json`.

## Troubleshooting

### Playwright browser missing

If you see errors about Chromium not installed:

```bash
playwright install
```

### Nothing gets detected / wrong price

Many apartment sites are dynamic and don’t expose clean selectors. This project includes a fallback that scans visible page text, but **you’ll get best results by adding selectors** in `config.json` per property:

- `selectors.price`: CSS selectors that contain the relevant 4x4 price or “starting at” price
- `selectors.promo`: CSS selectors that contain specials text

You can inspect a site with Chrome DevTools (right click → Inspect) and copy a stable selector.

#### Quick way (recommended): use the monitor’s selector suggestions

If the script can’t find a price/promo reliably, it will print **selector suggestions** in the console log like:

- `selectors.price: [...]`
- `selectors.promo: [...]`

Copy/paste those into the matching property in `config.json`. Example:

```json
{
  "name": "Vertex Tempe",
  "url": "https://www.vertextempe.com/",
  "strategy": "vertex_tempe",
  "unit_keywords": ["4x4", "4 bed", "4-bedroom", "4 bedroom", "4 bath"],
  "selectors": {
    "price": ["#somePriceId", "div.price", "[data-testid=\"price\"]"],
    "promo": ["div.specials-banner", "section.specials"]
  }
}
```

### Some sites fail, script still finishes

That’s expected. The monitor is designed to **skip failures** and continue, then write the updated `state.json`.

### Discord messages not sending

- Verify `discord_webhook_url` is correct and not the placeholder.
- Ensure your network allows outbound HTTPS.

## Notes / limits (keep it free + simple)

- Runs sequentially (simple + reliable).
- No paid APIs, no paid hosting, no paid scraping tools.
- Uses only a Discord webhook for alerts (no bot).

