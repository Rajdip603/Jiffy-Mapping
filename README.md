# Jiffy × JioMart — SKU Mapping Dashboard

Live, hosted, shareable. Deploy in 5 minutes.

## Deploy to Railway (free)

### Step 1 — Push this folder to GitHub
1. Go to github.com → New repository → name it `jiffy-mapping`
2. Upload all files (drag the whole folder onto the page)
3. Click Commit

### Step 2 — Deploy on Railway
1. Go to railway.app → Login with GitHub
2. New Project → Deploy from GitHub repo → select `jiffy-mapping`
3. Click **Add a Service → Database → PostgreSQL**
4. Railway auto-links the database and sets `DATABASE_URL` for you

### Step 3 — Get your link
1. Click your app service → Settings → Domains → Generate Domain
2. Copy the link — share it with your team

That's it. First deploy takes 3-4 minutes (ingesting Excel data into the database).
Every deploy after that is instant — data is safe in PostgreSQL.

## How decisions are saved
- Every Accept / Reject / No Match writes to PostgreSQL immediately
- Survives restarts, redeployments, anything
- Each user gets their own checkpoint — resume exactly where you left off
- Full audit trail of every decision and change
