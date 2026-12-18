# Meta Social Platform Publishing (Instagram / Facebook / Threads)

Generic reference for building multi-platform social publishing workflows on any n8n instance.

## Account ID Discovery

Before building a publishing workflow, discover the client's account IDs:

### Facebook Page ID
- Found in the Facebook Page settings or Graph API: `GET /v21.0/me/accounts` (with user token)

### Instagram Business Account ID
- Query the FB page for its linked IG business account: `GET /v21.0/{page_id}?fields=instagram_business_account{id,username}`
- **IG Business IDs start with `17841` and are ~17 digits.** A 15-digit "profile ID" from lookup tools is WRONG for the publishing API
- Use the helper workflow pattern to make this call via n8n-held credentials

### Threads User ID
- Found via Graph API Explorer with Threads host selected
- Save in the client's `.env` or workflow CONFIG node

## Instagram Publishing (2-step container flow)
On `graph.facebook.com`:
1. `POST /v21.0/{ig_user_id}/media?caption=...&image_url=...` → returns container `id`
2. `POST /v21.0/{ig_user_id}/media_publish?creation_id={container_id}` → publishes
- Scope needed: `instagram_content_publish`
- image_url must be a PUBLIC image URL

## Facebook Page Feed
- **Required scopes: `pages_manage_posts` + `pages_read_engagement`** (page token)
- Error `(#200)` = token lacks required scopes. Re-auth the n8n credential after adding permissions to the Meta app
- **User tokens get 403 #200 even with permissions granted.** Must use Page Access Token:
  1. `GET /{page-id}?fields=access_token` (with FB credential attached)
  2. POST `/{page-id}/feed` with `access_token` as query param — NO credential on the post node

## Threads Publishing
Host: **`graph.threads.net`** (rejects facebook-issued tokens: error 190)
Two-step container flow (mirrors Instagram):
1. `POST /v1.0/{threads_user_id}/threads?media_type=TEXT&text=...` → `creation_id` (500-char text limit; truncate to ~480)
2. `POST /v1.0/{threads_user_id}/threads_publish?creation_id={id}` → published post id
- Free: 250 posts/24h. No native n8n node — use HTTP Request nodes.
- **Token types matter:** APP tokens are rejected (error 190). Must generate a USER token at developers.facebook.com/tools/explorer with host=Threads, permissions `threads_basic` + `threads_content_publish`; verify by `/me` returning the username. Extend to long-lived via `/access_token?grant_type=th_exchange_token`.

## WordPress Featured Image
- n8n's WordPress node returns NO `_embedded` block (no featured media)
- Correct pattern: read `featured_media` (an ID) from the post → `GET /wp-json/wp/v2/media/{featured_media}?_fields=source_url,media_type` (public, no auth) → `source_url`
- Add a fallback image_url expression so missing images can't crash the branch

## LinkedIn (Organization / Company Page)

### Org URN Discovery (no admin/API access needed)
The numeric organization ID IS in the public company page HTML — fetch `https://www.linkedin.com/company/<vanity>/` (plain curl + browser User-Agent) and grep for:
- `data-semaphore-content-urn="urn:li:organization:<id>"` (on the sign-in semaphore link)
- `<code id="flagshipOrganizationTracking">` blob → `objectUrn`
Cross-check: the semaphore link's `entityUrn` query param contains the same `/company/<vanity>` — confirms the ID belongs to that page. The ID is NOT in `fsd_company:` form in public HTML; don't waste a user's time with console snippets before grepping the fetched HTML for `urn:li:organization:`.

### Posting Scopes (the #1 blocker)
- Personal profile posting: `w_member_social`. Company page posting: **`w_organization_social`** — a token with only member scope returns `403 ACCESS_DENIED … "Data Processing Exception while processing fields [/author]"` on `/v2/ugcPosts` even with a VALID org URN. The 403 names the `/author` field — that combination (valid URN + 403 on author) = missing scope, not a bad URN.
- n8n's `LinkedIn account` credential requests `w_organization_social` automatically when "Organization Support" is ON (default) — but the LinkedIn DEVELOPER APP must also have the "Share on LinkedIn" product added, or the scope is silently absent from the token.
- Fix: linkedin.com/developers/apps → app → Products → add "Share on LinkedIn" → reconnect the credential in n8n (sign in as page admin).

### Organization Post Body (ugcPosts)
```json
{
  "author": "urn:li:organization:<id>",
  "lifecycleState": "PUBLISHED",
  "specificContent": { "com.linkedin.ugc.ShareContent": {
    "shareCommentary": { "text": "<post text>" },
    "shareMediaCategory": "NONE" } },
  "visibility": { "com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC" }
}
```

### Client Content Preferences (StartMit page)
- LinkedIn content must be HUMANIZED: full vocabulary blacklist applied (leverage/utilize/facilitate/streamline/robust/seamless/delve/navigate/unlock/harness/foster/cultivate/fundamentally/essentially/ultimately/crucially/notably/landscape/ecosystem/paradigm/realm/tapestry/journey/game-changer/deep dive/at the end of the day/"It's not just X, it's Y"/"In today's fast-paced world"), em-dash cap 1/100 words, no stacked triads, no staccato runs, passive <10%
- NO title/headline: posts start directly with the hook sentence — never a heading line, topic label, or bold title
- The user uploads posts MANUALLY — deliver drafts + a quality report to Telegram; no auto-publish path

## Sequential Publisher Architecture (proven design)
```
Parse → IF Platform A? → publish+sheet → IF Platform B? → 2-step+sheet → ... → Notification
```
- Each IF reads the sheet's per-platform column → skips done platforms → idempotent retries
- Only the LAST platform's sheet update writes STATUS=done; others write only their own column
- Error outputs → notification; notification texts reference ONLY the Parse node (never sibling branch nodes)