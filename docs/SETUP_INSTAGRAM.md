# SETUP_INSTAGRAM – account, Meta app and token (manual steps for Tobias)

Uses the **Instagram API with Instagram Login** (host `graph.instagram.com`, no Facebook Page needed).
Checked against Meta's docs on 2026-12-09; menu names in the Meta dashboard change often, so follow the
current labels if they differ.

## 1. Instagram account

1. Create the Instagram account for the bot (or use an existing one).
2. In the Instagram app: **Settings → Account type and tools → Switch to professional account → Creator**.
3. Bio: add a clear note, e.g. *"All images are AI-generated."* (part of the AI labeling decision).

## 2. Meta app

1. Go to <https://developers.facebook.com/apps> and log in (a Meta developer account is needed).
2. **Create app** → use case for Instagram (managing messaging & content) → app type **Business**.
3. In the app dashboard, open **Instagram → API setup with Instagram business login**.
4. Add your Instagram account (it gets an **Instagram Tester** / app role; accept the invite in Instagram under
   **Settings → Apps and websites → Tester invites** if asked).
5. Permissions needed: `instagram_business_basic`, `instagram_business_content_publish`.
   Your own account works with Standard Access, so no App Review is needed (Advanced Access would need it).

### Current state on 2026-12-09 and known blocker

- App **"kira-bot"** exists (use case *Manage messaging & content on Instagram*), created with a new bot Facebook account.
- Blocker: the dashboard wanted a **Business Portfolio**, and the new Facebook account is "too new" to create one.
- Fix options, in this order:
  1. In the app dashboard under **App roles → Roles**, add your **personal Facebook account as Administrator**,
     accept the invite, and create/attach the Business Portfolio with that account.
  2. Check whether the path **Instagram → API setup with Instagram business login → Generate token** works
     without a portfolio. Meta's docs for Instagram Login name no Facebook Page or portfolio requirement; the
     portfolio prompt usually belongs to the Facebook-Login / "unified" setup.
- Never paste passwords or tokens into chats, issues or commits. The token goes only into `.env`.

## 3. Token and user id

1. In **Instagram → API setup with Instagram business login**, click **Generate token** next to the account,
   log in to Instagram, copy the token. Dashboard tokens are **long-lived (60 days)**.
2. Get the Instagram user id (PowerShell):
   ```powershell
   $token = "<paste token>"
   Invoke-RestMethod "https://graph.instagram.com/v26.0/me?fields=user_id,username,account_type&access_token=$token"
   ```
3. Put both into `.env` in the repo folder (gitignored, never commit it):
   ```
   IG_ACCESS_TOKEN=<token>
   IG_USER_ID=<user_id>
   ```
4. Check: `python main.py ig-check` prints the account and the publishing quota (100 API posts / 24 h).

## 4. Refresh the token

Long-lived tokens expire after 60 days. A token that is at least 24 h old and still valid can be extended:

```powershell
python main.py ig-check --refresh-token
```

This prints a new token (valid 60 days again); replace `IG_ACCESS_TOKEN` in `.env`. Set a reminder every ~50 days.

## 5. cloudflared (media hosting)

Meta downloads the image from a public URL. `insta_bot/tunnel.py` opens a **Cloudflare Quick Tunnel** only
while publishing and serves only `output/outbox/`. No Cloudflare account is needed.

```powershell
winget install --id Cloudflare.cloudflared
cloudflared --version
```

If `cloudflared` is not on `PATH`, set `[instagram].cloudflared` in `config.toml` to the full path of the exe.

## 6. First real post

```powershell
python main.py run            # asks for approval before publish_post
```

Every post: watermark "AI" on the image, "AI-generated image." + `#aigenerated` in the caption, and the
container is created with `is_ai_generated=true` (Instagram's own AI label).
