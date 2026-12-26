# Deploying Circuiter Studio & Hosted MCP

Circuiter ships as a single self-contained Docker image (`Dockerfile`) bundling Python, KiCad 8 (`kicad-cli`), and OpenJDK 21 (for optional Freerouting), with persistent `/data` storage and HTTPS-ready hosted authentication (`CIRCUITER_REQUIRE_AUTH=1`).

## 1. Local Docker (behind a TLS reverse proxy or localhost)

```bash
docker compose up --build -d
# Landing page: http://127.0.0.1:8000/
# Studio app:   http://127.0.0.1:8000/studio
# Health check: http://127.0.0.1:8000/api/health
```

`docker-compose.yml` binds to `127.0.0.1:8000` by default so credentials are never exposed over plaintext HTTP on public interfaces. Put Caddy or nginx with automatic TLS in front when self-hosting on a VPS.

## 2. Deploy to Fly.io (Recommended — includes TLS + persistent `/data` volume)

```bash
fly auth login
fly launch --copy-config --no-deploy
fly volumes create circuiter_data --size 10 --region iad
# Optional: set one or more LLM provider keys (otherwise Demo mode works out of the box)
fly secrets set ANTHROPIC_API_KEY="sk-ant-..."
# Optional: connect a managed PostgreSQL database instead of SQLite
# fly secrets set DATABASE_URL="postgresql://user:pass@host:5432/circuiter"
fly deploy
```

## 3. Deploy to Render

1. Connect your private GitHub repo in the Render dashboard.
2. Render automatically reads `render.yaml` (Docker runtime, `/api/health` check, 10 GB persistent `/data` disk, `CIRCUITER_REQUIRE_AUTH=1`).
3. Add `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY` / `GEMINI_API_KEY`) in Environment Variables and click **Deploy**.

## 4. Deploy to Railway

1. Create a new Railway project from your private GitHub repo (`railway.json` configures the Dockerfile build and `/api/health` check).
2. Attach a persistent Volume mounted at `/data` and set `RAILWAY_RUN_UID=0` (required by Railway so mounted volumes are writable by the container; `Dockerfile` automatically binds to Railway's injected `PORT`).
3. Set `CIRCUITER_REQUIRE_AUTH=1` and your LLM API key(s).

## 5. Connecting Hosted MCP (Claude Desktop / Cursor / Windsurf)

1. Open `https://<your-domain>/studio`, click **Account**, create an account, and generate a `circ_...` API key.
2. Configure your MCP client to call `POST https://<your-domain>/mcp` with header:
   ```
   Authorization: Bearer circ_<your-key>
   ```
3. In hosted mode (`CIRCUITER_REQUIRE_AUTH=1`), every user gets an isolated workspace and server-side filesystem `import_kicad` is disabled (use `POST /api/boards/upload-zip` in Studio instead).

## 6. Google Sign-In, Owner Analytics & Self-Improvement

To require users to sign in with Google before using Studio and unlock the Owner Analytics Dashboard:

1. Create an **OAuth 2.0 Web Client** in [Google Cloud Console](https://console.cloud.google.com/apis/credentials) and add the authorized redirect URI:
   ```text
   https://<your-domain>/api/auth/google/callback
   ```
2. Set these environment variables on your host (Fly.io, Render, Railway, or Docker):
   - `CIRCUITER_REQUIRE_AUTH=1` — enforces mandatory sign-in gate before using Studio.
   - `GOOGLE_CLIENT_ID=...` and `GOOGLE_CLIENT_SECRET=...` — enables **Continue with Google**.
   - `GOOGLE_REDIRECT_URI=https://<your-domain>/api/auth/google/callback` — optional override (auto-detected from request host + `X-Forwarded-Proto`).
   - `CIRCUITER_ADMIN_EMAILS=you@example.com` — comma-separated owner email(s) that can view **Analytics** (`GET /api/admin/analytics`) and export KiCad-verified opt-in self-improvement traces (`POST /api/admin/self-improve/export-sft`) for periodic LoRA retraining.

## 7. Usage-Based Billing, Stripe Checkout & Zelle Top-Ups

Every registered account starts with **6 free circuit builds** and **10 free Hardware Advisor prompts**. Once exhausted, users pay purely by actual token usage & task complexity from a prepaid credit wallet on `/pricing`.

- **Automated Card / Apple Pay (Stripe Checkout):**
  - `STRIPE_SECRET_KEY=sk_live_...` (or `sk_test_...`) — enables instant Checkout Sessions (`POST /api/billing/stripe/checkout`).
  - `STRIPE_WEBHOOK_SECRET=whsec_...` — verifies `checkout.session.completed` webhooks at `POST https://<your-domain>/api/billing/stripe/webhook` and credits wallets automatically.
- **Zero-Fee Zelle Bank Transfers (Reference-Code Verification):**
  - `CIRCUITER_ZELLE_RECIPIENT=payments@yourdomain.com` (or your Zelle-enrolled US phone number).
  - `CIRCUITER_ZELLE_NAME=Circuiter LLC` — recipient name displayed to users on `/pricing`.
  - Users receive a unique memo code (e.g. `CIRC-7K9M2P`), send via their banking app, and submit their sender name. Approve or reject pending transfers with one click inside Studio's **Analytics → Payments & Zelle Verification Queue**.
