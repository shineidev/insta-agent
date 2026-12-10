# SETUP_DISCORD – review channel as publish target

Decided 2026-12-10 (Tobias): until Instagram is set up, `main.py run` posts the finished draft (image +
caption) to a Discord channel. It also works as a review channel later (`targets = ["discord", "instagram"]`).

## Steps (once, ~2 minutes)

1. In Discord: your server → the review channel → **Edit Channel** (gear icon) → **Integrations** →
   **Webhooks** → **New Webhook** → name it (e.g. `insta-agent`) → **Copy Webhook URL**.
2. Put the URL into `.env` on Giad (never into chat, config.toml or git – anyone with the URL can post):
   ```
   DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...
   ```
3. `config.toml`:
   ```toml
   [publish]
   targets = ["discord"]
   ```
4. Run:
   ```powershell
   python main.py run          # asks for approval before posting; --auto skips that
   ```

The message shows the watermarked image and the full caption (incl. "AI-generated image." and `#aigenerated`)
as an embed. Mentions are disabled, so a caption can never ping `@everyone`.
