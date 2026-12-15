# Make the GitHub repo private without breaking the automation

Status: **READY, NOT STARTED.** Nothing here has been run yet.

Prepared 15 Dec 2026 for `jemo21/yt-ops`. The server is `jemo21.duckdns.org`, and the code lives in `/opt/yt-ops`.

## Why this needs care

The server pulls new code every 15 minutes with `git pull`. The cron job `/etc/cron.d/yt-ops-update` runs `/usr/local/bin/yt-ops-autoupdate`. The pull uses the public address `https://github.com/jemo21/yt-ops.git`, with no login.

Once the repo is private, that pull fails. Videos keep running, but **code updates stop arriving**, and the only sign is an error in `/var/log/yt-ops-update.log`. So the server must get a read-only **deploy key** *before* the repo is switched to private.

| What | Affected? | Handled in |
| --- | --- | --- |
| Server auto-update (`git pull`) | **Yes, breaks** | Part A |
| Building a new server (`cloud-config` downloads `bootstrap.sh` from raw.githubusercontent and runs `git clone`) | Yes, only when rebuilding | Part D |
| Privacy-policy page (`docs/privacy.html`), if GitHub Pages serves it | Maybe | Part C |
| Copying workflow JSON from GitHub raw in the browser | Works only while logged in to GitHub | No change needed |
| n8n, producer, YouTube, Sheets, Telegram, Claude Code sessions | No | None |

Who does what:
- **Owner:** steps on the server (SSH or Hetzner console) and in GitHub Settings.
- **Claude:** checks before and after, and the repo changes in Parts C and D.

---

## Part A: give the server a read-only deploy key (owner, on the server)

Log in as root: `ssh root@jemo21.duckdns.org`, or open the Hetzner Cloud console.

### A1. Make the key

```bash
ssh-keygen -t ed25519 -N "" -C "yt-ops server (read-only)" -f /root/.ssh/yt-ops-deploy
cat /root/.ssh/yt-ops-deploy.pub
```

Copy the single line printed by `cat` (it starts with `ssh-ed25519`). It is the **public** half, so it is safe to paste into GitHub. Never copy or share `/root/.ssh/yt-ops-deploy` (the file without `.pub`).

### A2. Add it to GitHub (owner, in the browser)

1. Go to github.com/jemo21/yt-ops, then **Settings → Deploy keys → Add deploy key**.
2. Title: `yt-ops server (Hetzner)`. Key: paste the line.
3. **Leave "Allow write access" unticked.**
4. Click **Add key**.

### A3. Tell SSH to use the key for GitHub, and trust GitHub's host key

```bash
cat >> /root/.ssh/config <<'EOF'
Host github.com
  HostName github.com
  User git
  IdentityFile /root/.ssh/yt-ops-deploy
  IdentitiesOnly yes
EOF
chmod 600 /root/.ssh/config

ssh-keyscan -t ed25519 github.com >> /root/.ssh/known_hosts
ssh-keygen -lf <(ssh-keyscan -t ed25519 github.com 2>/dev/null)
```

The last line must show `SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU`. That is GitHub's published ED25519 fingerprint; check it against docs.github.com, "GitHub's SSH key fingerprints". **If it differs, stop.**

### A4. Test the key

```bash
ssh -T git@github.com
```

Expected: `Hi jemo21/yt-ops! You've successfully authenticated, but GitHub does not provide shell access.`

### A5. Switch the server's copy of the repo to SSH and pull once

```bash
cd /opt/yt-ops
git remote -v                                  # note the old address (https://github.com/jemo21/yt-ops.git)
git remote set-url origin git@github.com:jemo21/yt-ops.git
git pull
git remote -v                                  # should now show git@github.com:jemo21/yt-ops.git
```

The `git pull` must end without an error. "Already up to date." is fine.

### A6. Run the auto-updater by hand once

```bash
/usr/local/bin/yt-ops-autoupdate; echo "exit=$?"
tail -n 5 /var/log/yt-ops-update.log
```

Expected: `exit=0`. If the producer is rendering, the output says "producer busy, update postponed". That is fine, but wait until it is idle and run it again, so you see a real pull succeed.

**Rollback for Part A** (the repo is still public, so this always works):

```bash
cd /opt/yt-ops && git remote set-url origin https://github.com/jemo21/yt-ops.git
```

---

## Part B: switch the repo to private (owner, in the browser)

Do this only after A4, A5 and A6 all passed.

1. Go to github.com/jemo21/yt-ops, then **Settings → General → Danger Zone → Change repository visibility → Make private**.
2. Confirm.

Claude may try to do this by API instead (`gh api -X PATCH repos/jemo21/yt-ops -F private=true`), but only on the owner's go-ahead. The session's proxy may refuse that call. If it does, use the Settings page.

### B1. Check after switching (on the server)

```bash
cd /opt/yt-ops && git pull && /usr/local/bin/yt-ops-autoupdate; echo "exit=$?"
```

Both must succeed now that the repo is private.

### B2. Check with Claude

Ask Claude to:
- run **TOOLS · Producer health**;
- push a tiny harmless change to `main`, if you agree;
- then confirm that the server picked it up within about 15 minutes. Either the `features` list changes, or `/var/log/yt-ops-update.log` shows `updating <old> -> <new>`.

**Rollback for Part B:** in Settings, make the repo public again. The SSH address keeps working whether the repo is public or private.

---

## Part C: privacy-policy page (only if GitHub Pages serves it)

1. Check **Settings → Pages** in the repo. Claude can't see this setting from its session.
   - If Pages is **off**, skip Part C.
   - If Pages is **on** and the Google OAuth consent screen links to the `github.io` privacy page, read on. Pages on a private repo needs a paid GitHub plan, so the page would go offline.
2. If so, Claude adds to `Caddyfile`, above the final `handle` block:

   ```
   	# public privacy policy (for the Google OAuth consent screen)
   	handle /privacy* {
   		rewrite * /privacy.html
   		root * /srv/docs
   		file_server
   	}
   ```

   and adds this volume to the `caddy` service in `docker-compose.yml`:

   ```yaml
         - ./docs:/srv/docs:ro
   ```

3. After the server auto-updates, open https://jemo21.duckdns.org/privacy and check that the page loads.
4. **Owner:** in Google Cloud Console, go to **APIs & Services → OAuth consent screen**. Change the privacy policy link to `https://jemo21.duckdns.org/privacy` and save.

Do Part C **before** Part B, so the page never goes offline.

---

## Part D: rebuilding the server later (repo changes, Claude)

A brand-new server can no longer download `bootstrap.sh` or clone the repo anonymously. When a rebuild is needed, either:

- **Simplest:** make the repo public for the few minutes the setup takes, then private again, then do Part A on the new server.
- **Or:** Claude changes `deploy/cloud-config.template.yml` and `deploy/bootstrap.sh` to take a fine-grained, read-only GitHub token (Contents: read, this repo only). The token is pasted into the cloud-config at creation time, like the DuckDNS token, and is used for the first download and clone. Then the setup switches to a deploy key as in Part A.

Not urgent: it only matters if the server is ever recreated.

---

## Order to run

1. Part C, only if Pages is on.
2. Part A (A1–A6).
3. Part B, then B1 and B2.
4. Claude updates the docs and change log, and notes the SSH remote in the setup notes.
5. Part D later, or never.

## Notes

- Making the repo private hides it from now on, but anything already public may have been copied. Claude has **not** scanned the files or the history for leaked secrets. Ask for a scan first if you want one.
- The server only needs read access, so the deploy key has no write access. Remove it any time under Settings → Deploy keys.
