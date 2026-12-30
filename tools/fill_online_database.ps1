<#
Fills PayGuard's online database. Run it in your own terminal:

    powershell -ExecutionPolicy Bypass -File .\tools\fill_online_database.ps1

You paste the Neon address and choose a password for your own account. Both stay hidden and are not saved.
It is safe to run again: published days and decisions are left as they are.

Add -AppAddressOnly if you only need the app's address again. It gives the app a new password, so an app
that is already online needs the new address too.

Add -FromClipboard to skip pasting: the script waits until you click Copy in Neon and picks the address up.
#>
param(
    [string]$Name = "lead",   # visitors can see this name on decisions
    [switch]$AppAddressOnly,
    [switch]$FromClipboard
)
$ErrorActionPreference = "Stop"
$python = "$HOME\.venvs\payguard\Scripts\python.exe"
Set-Location (Split-Path $PSScriptRoot)

function Read-Hidden([string]$Prompt) {
    # Read-Host shows a star for each character, so you can see that typing works.
    (New-Object System.Net.NetworkCredential("", (Read-Host $Prompt -AsSecureString))).Password
}

function Invoke-Step([string]$What, [string[]]$Arguments) {
    Write-Host "`n== $What" -ForegroundColor Cyan
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$What failed. Nothing after this step was run." }
}

try {
    if ($FromClipboard) { Write-Host "Waiting. In Neon's Connect window, turn connection pooling off and click Copy snippet. Type nothing here." -ForegroundColor Cyan }
    else { Write-Host "In Neon, open Connect, turn connection pooling off, and copy the address that starts with postgresql://" }
    $warned = $false
    while ($true) {
        if ($FromClipboard) {
            # Only a Neon owner's address is used. Anything else on the clipboard is ignored and never shown.
            $owner = "$(Get-Clipboard -Raw)".Trim()
            if ($owner -match "^postgres(ql)?://(?!payguard_web:)[^:\s]+:[^@\s*]+@[^/\s]+/\S+$") {
                if ($owner -notmatch "-pooler\.") { Write-Host "Got the address."; break }
                if (-not $warned) { Write-Host "That is the pooled address. Turn connection pooling off and copy it again." -ForegroundColor Yellow; $warned = $true }
            }
            Start-Sleep -Milliseconds 500
            continue
        }
        $owner = (Read-Hidden "Paste the Neon address here and press Enter (it stays hidden)").Trim()
        if ($owner -match "-pooler\.") { Write-Host "That is the pooled address. Turn connection pooling off and copy it again." -ForegroundColor Yellow }
        elseif ($owner -notmatch "^postgres(ql)?://[^:\s]+:[^@\s]+@[^/\s]+/\S+$") { Write-Host "That is not a complete address. It should start with postgresql:// and contain the password." -ForegroundColor Yellow }
        else { break }
    }
    if (-not $AppAddressOnly) {
        Write-Host "`nNow choose a password for your own PayGuard account, called '$Name'. You see a star for each character."
        while ($true) {
            $password = Read-Hidden "New password, 12 or more characters"
            if ($password.Length -lt 12) { Write-Host "That has $($password.Length) characters. It needs 12 or more." -ForegroundColor Yellow }
            elseif ($password -cne (Read-Hidden "Type the same password again")) { Write-Host "The two did not match. Try again." -ForegroundColor Yellow }
            else { break }
        }
    }
    $env:PAYGUARD_OWNER_DB = $owner
    # The web app gets its own limited login, so it never holds the owner's password.
    $env:PAYGUARD_WEB_PASSWORD = & $python -c "import secrets; print(secrets.token_hex(24))"

    Invoke-Step "Set up the tables and the app's limited login" @("-m", "p2p.db")
    if (-not $AppAddressOnly) {
        Invoke-Step "Upload the review queue (a few minutes)" @("-m", "p2p.publish")
        Invoke-Step "Create the read-only visitor account" @("-m", "p2p.accounts", "--visitor")
        $env:PAYGUARD_NEW_PASSWORD = $password
        Invoke-Step "Create your own account, called '$Name'" @("-m", "p2p.accounts", $Name, "lead")
        Remove-Item Env:PAYGUARD_NEW_PASSWORD
    }

    $web = $owner -replace "^(postgres(?:ql)?://)[^@]+@", "`${1}payguard_web:$($env:PAYGUARD_WEB_PASSWORD)@"
    $env:PAYGUARD_CHECK = $web
    Invoke-Step "Check that the app's login works and cannot change history" @("-c", @'
import os, sys, psycopg
with psycopg.connect(os.environ['PAYGUARD_CHECK']) as con:
    con.execute('SET ROLE payguard_app')
    print('Days ready:', con.execute('SELECT count(*) FROM queue_day').fetchone()[0])
    try:
        con.execute('DELETE FROM audit_log')
    except psycopg.errors.InsufficientPrivilege:
        print('History is protected')
    else:
        sys.exit('The app could change history')
'@)

    Write-Host "`nThe database is ready." -ForegroundColor Green
    do {
        Set-Clipboard $web
        Write-Host "COPIED. Go to Render, click the box next to PAYGUARD_DB, and press Ctrl+V. Paste it nowhere else." -ForegroundColor Green
        $reply = Read-Host "Keep this window open. Press Enter to copy again, or type finish once the site works"
    } while ($reply.Trim() -ne "finish")
    Set-Clipboard " "   # do not leave the address on the clipboard
} finally {
    Remove-Item Env:PAYGUARD_OWNER_DB, Env:PAYGUARD_WEB_PASSWORD, Env:PAYGUARD_NEW_PASSWORD, Env:PAYGUARD_CHECK -ErrorAction SilentlyContinue
}
