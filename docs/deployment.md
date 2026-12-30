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

In Neon, create a project with **PostgreSQL 16** (Neon suggests a newer one) in **AWS Singapore**, next to the app. Neither can be changed later. Copy its connection address with connection pooling **turned off**. The app sets its limited role per connection, which a pooler can break.

### 2. Set it up and publish

This script does steps 2 and 3 in one go. It asks for the owner's address and a password for your own account, and hides both:

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\fill_online_database.ps1
```

At the end it can copy the app's limited address for step 4. To do it by hand instead:

Run these on your computer, in one PowerShell window. The first asks for the owner's address and hides it, so that it is not kept in the command history.

```powershell
$env:PAYGUARD_OWNER_DB = [Net.NetworkCredential]::new("", (Read-Host "Paste the Neon address" -AsSecureString)).Password.Trim()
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

The first creates the read-only account behind the **Look around without an account** button. Nobody can sign in to it with a password. The second is your own account and asks for a password.

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.accounts --visitor
```

```powershell
& "$HOME\.venvs\payguard\Scripts\python.exe" -m p2p.accounts YOUR-NAME lead
```

Never share a reviewer or lead account. Visitors can read every note and see who wrote it, so choose a name you don't mind being public.

### 4. Start the app

1. In Render, choose **New > Blueprint** and select the `payguard` repository. It reads `render.yaml`.
2. For `PAYGUARD_DB`, use the database address with the user `payguard_web` and the password from step 2. To see it, run `$env:PAYGUARD_WEB_PASSWORD`.
3. Never give Render the owner's address.

### 5. Check it

- `https://YOUR-APP.onrender.com/readyz` shows `"status":"ok"`.
- **Look around without an account** opens the queue, and no decision buttons are shown. Signing in with your own account works.
- **The sign-in limit counts visitors correctly.** Open the app once, then find the newest line with `/api/me` in Render's log. (Lines with `/healthz` are Render's own checks.) If it says `"proxies": 2`, set `PAYGUARD_PROXIES` to `2`, and so on. If the number is too low, everyone shares one limit. If it is too high, a visitor could avoid the limit. Do this from an ordinary browser, because a visitor can add made-up addresses.
- If Render reports a failed health check, look for status 400 in its log. That means its checker uses another host name, which must be added to `PAYGUARD_HOSTS`.
- Close the terminal afterwards, so the owner's address is not left in it.

## What has not been tested

The commands above were rehearsed on a separate local PostgreSQL with a limited owner, like a hosted one. Neither Neon nor Render has been tried. The most likely surprises are the health check above, Neon's rules for creating the web login, and how many proxies Render puts in front of the app.
