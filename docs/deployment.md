# Deploying PayGuard

## On one machine with Docker

1. Copy `.env.example` to `.env` and fill in two passwords.
2. Run `docker compose up --build --wait db web`.
3. Publish the queue and create accounts, using the owner's address on port 5433 (steps 2 and 3 below).

GitHub builds and tests this container on every push. It has not been run on the author's own computer.

## Online, on free plans

**Status: prepared, not yet done.** Suggested hosts: [Neon](https://neon.com) for the database and [Render](https://render.com) for the app. Plans change, so check their current limits first.

- Render's free app sleeps after 15 minutes without visitors and takes about a minute to wake.
- Render's own free database is deleted after about a month, which is why the database goes elsewhere.

### 1. Create the database

In Neon, create a project with **PostgreSQL 16**. Copy its connection address with connection pooling **turned off**. The app sets its limited role per connection, which a pooler can break.

### 2. Set it up and publish

Run these on your computer. Replace the address first, and keep it private: it is the owner's.

```powershell
$env:PAYGUARD_OWNER_DB = "postgresql://OWNER:PASSWORD@HOST/DATABASE?sslmode=require"
```

```powershell
$env:PAYGUARD_WEB_PASSWORD = & "$HOME\.venvs\payguard\Scripts\python.exe" -c "import secrets; print(secrets.token_hex(24))"
```

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.db
```

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.publish
```

### 3. Create accounts

Each command asks for a password.

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.accounts visitor auditor
```

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.accounts prithiv lead
```

Share only the read-only `visitor` account publicly. Notes are visible to everyone who signs in, so a public reviewer account would let strangers post text on your site.

### 4. Start the app

1. In Render, choose **New > Blueprint** and select the `payguard` repository. It reads `render.yaml`.
2. For `PAYGUARD_DB`, use the database address with the user `payguard_web` and the password from step 2. To see it, run `$env:PAYGUARD_WEB_PASSWORD`.
3. Never give Render the owner's address.

### 5. Check it

- `https://YOUR-APP.onrender.com/readyz` shows `"status":"ok"`.
- Signing in works, and `visitor` cannot decide a case.
- If Render reports a failed health check, look for status 400 in its log. That means its checker uses another host name, which must be added to `PAYGUARD_HOSTS`.
- Close the terminal afterwards, so the owner's address is not left in it.

## What has not been tested

The commands above were rehearsed on a separate local PostgreSQL with a limited owner, like a hosted one. Neither Neon nor Render has been tried. The most likely surprises are the health check above and Neon's rules for creating the web login.
