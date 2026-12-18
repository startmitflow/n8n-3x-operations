# Identity Verification Providers — Endpoint Reference

Per-provider notes for KYC/identity-verification APIs integrated via n8n. Update this file when adding a new provider or when an endpoint shape changes.

## Working with these APIs in n8n

- **Auth headers are typically custom, not OAuth.** The `httpHeaderAuth` credential pattern (one named header + one value) is the right shape — store the secret in the credential, pass any public header (like `AppId`) as a static `headerParameters` value on the HTTP node. See `SKILL.md § HTTP Request node + httpHeaderAuth credential` for the binding rules.
- **Always probe the live sandbox before committing a design.** Doc-researched endpoint paths are often wrong (see Dojah row below). Run a 2-minute `curl` against the sandbox with the documented test values before you write a single n8n node.
- **Sandbox never returns real data.** Mock data is for shape verification only — never gate live trust decisions on sandbox output.
- **Billing is per-call, prepaid wallet.** A low balance returns `402 Payment Required`; the wallet is queryable. Sandbox never charges.

---

## Dojah (docs.dojah.io)

African identity verification. Sandbox base: `https://sandbox.dojah.io`. Production: `https://api.dojah.io`.

**Auth headers (raw, NOT Bearer):**
- `Authorization: <secret_key>`
- `AppId: <app_id>`

**Sandbox test values (verified):**

| Test | Value |
| --- | --- |
| NIN | `70123456789` |
| BVN | `22222222222` |
| Phone | `09011111111` |
| RC / CAC | `1261103`, `14320749` |
| TIN | `18609323-0001` |
| NUBAN | acct `3046507407`, bank code `011` |
| OTP (validate) | `1234` |

**Nigeria individual verification — correct endpoint shapes:**

| Lookup | Endpoint | Returns |
| --- | --- | --- |
| NIN basic | `GET /api/v1/kyc/nin?nin=…` | Names, DOB, phone, photo |
| NIN advanced | `GET /api/v1/kyc/nin/advance?nin=…` | + birth details, residence, origin, next of kin |
| NIN premium | `GET /api/v1/kyc/nin/premium?nin=…` | + demographics, profession, previous name/address, signature |
| BVN basic | `GET /api/v1/kyc/bvn?bvn=…` | Per-field confidence flags only (no names) — NOT useful for identity data |
| **BVN full** | `GET /api/v1/kyc/bvn/full?bvn=…` | Names, DOB, photo, phones — **use this for identity data** |
| BVN advanced | `GET /api/v1/kyc/bvn/advance?bvn=…` | + email, enrollment bank, LGA, marital status, etc. |
| Phone basic | `GET /api/v1/kyc/phone_number/basic?phone_number=…` | Names, DOB, phone |
| Phone advanced | `GET /api/v1/kyc/phone_number?phone_number=…` | + photo + customer ID |

**Pitfall — endpoint paths are NOT what the docs read at first glance.** The phone path includes the literal segment `_number_` AND a `/basic` suffix; the BVN basic endpoint returns no names. Researching by topic alone is not enough — the live `curl` is.

**Error codes (apply to most endpoints):**

| Code | Meaning |
| --- | --- |
| 400 | Bad request — missing or malformed parameter |
| 401 | Missing/invalid key or AppId, or stray `Bearer` prefix on `Authorization` |
| 402 | Wallet balance too low |
| 404 | No record for the supplied identifier |
| 422 | Unprocessable (e.g. unknown `sender_id` for messaging) |
| 424 | Upstream source unavailable — retry |
| 429 | Rate-limited — back off |

**OTP messaging flow (when needed):**
- Send: `POST /api/v1/messaging/otp` — body `{sender_id, destination, channel, email?, length?, expiry?, priority?, otp?}`. Returns `{entity: {reference_id, destination, status}}`. Hold the `reference_id` to validate.
- Validate: `GET /api/v1/messaging/otp/validate?code=<code>&reference_id=<ref>` — returns `{entity: {valid: true|false}}`.
- Sandbox OTP is always `1234`.

**Country coverage (individual verification):** Nigeria, Ghana, Kenya, Uganda, South Africa, Angola, Zambia, Zimbabwe, plus Canada & UK eKYC.

**Production migration from sandbox (1 PUT each):**
1. URL: `sandbox.dojah.io` → `api.dojah.io`
2. Credential `value`: sandbox secret → live secret (n8n UI)
3. `AppId` header value: sandbox AppId → live AppId
4. Fund the Dojah wallet before going live.
