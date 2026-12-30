<#
Fills PayGuard's online database. Run it in your own terminal:

    powershell -ExecutionPolicy Bypass -File .\tools\fill_online_database.ps1

You paste the Neon address and choose a password for your own account. Both stay hidden and are not saved.
It is safe to run again: published days and decisions are left as they are.
#>
param([string]$Name = "lead")   # visitors can see this name on decisions
$ErrorActionPreference = "Stop"
$python = "$HOME\.venvs\payguard\Scripts\python.exe"
Set-Location (Split-Path $PSScriptRoot)

function Invoke-Step([string]$What, [string[]]$Arguments) {
    Write-Host "`n== $What" -ForegroundColor Cyan
    & $python @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$What failed. Nothing after this step was run." }
}

try {
    Write-Host "In Neon, open Connect, turn connection pooling off, and copy the address that starts with postgresql://"
    while ($true) {
        $typed = Read-Host "Paste the Neon address here and press Enter (it stays hidden)" -AsSecureString
        $owner = (New-Object System.Net.NetworkCredential("", $typed)).Password.Trim()
        if ($owner -match "-pooler\.") { Write-Host "That is the pooled address. Turn connection pooling off and copy it again." -ForegroundColor Yellow }
        elseif ($owner -notmatch "^postgres(ql)?://[^:\s]+:[^@\s]+@[^/\s]+/\S+$") { Write-Host "That is not a complete address. It should start with postgresql:// and contain the password." -ForegroundColor Yellow }
        else { break }
    }
    $env:PAYGUARD_OWNER_DB = $owner
    # The web app gets its own limited login, so it never holds the owner's password.
    $env:PAYGUARD_WEB_PASSWORD = & $python -c "import secrets; print(secrets.token_hex(24))"

    Invoke-Step "Set up the tables and the app's limited login" @("-m", "p2p.db")
    Invoke-Step "Upload the review queue (a few minutes)" @("-m", "p2p.publish")
    Invoke-Step "Create the read-only visitor account" @("-m", "p2p.accounts", "--visitor")
    Invoke-Step "Create your own account, called '$Name'. Choose a password of 12 or more characters (it stays hidden)" @("-m", "p2p.accounts", $Name, "lead")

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

    Write-Host "`nThe database is ready. Keep this window open for the Render step." -ForegroundColor Green
    while ((Read-Host "When Render asks for PAYGUARD_DB, press Enter here to copy the app's address, or type q to finish") -ne "q") {
        Set-Clipboard $web
        Write-Host "Copied. Paste it into PAYGUARD_DB in Render, and nowhere else."
    }
    Set-Clipboard " "   # do not leave the address on the clipboard
} finally {
    Remove-Item Env:PAYGUARD_OWNER_DB, Env:PAYGUARD_WEB_PASSWORD, Env:PAYGUARD_CHECK -ErrorAction SilentlyContinue
}
