# Algophony Blind Listen (`apps/blind-listen`)

Standalone, deploy-ready **Blind Human Listening Micro-App** for **Track 2 (`Algophony-Synth`)** of *The Algophony Test*.

Designed as a calm, distraction-free dark-room acoustic listening laboratory with strict server-side ground-truth isolation, zero visual waveform/spectrogram leaks, mandatory browser-synthesized headphone calibration, matched-pair separation, and pluggable persistence for local, Docker, Vercel, Cloudflare, or Hugging Face Docker Space deployments.

---

## 10-Second Local Quickstart

```bash
cd apps/blind-listen
npm install
npm run seed:demo
npm run dev
```

Open [http://127.0.0.1:3002](http://127.0.0.1:3002).

`npm run seed:demo` generates 8 deterministic 10.0-second, 32 kHz mono 16-bit PCM WAV fixtures (3 matched pairs + 2 attention/anchor controls), a public manifest, and a sealed server key inside gitignored `.demo-bundle/`.

---

## Scientific Protocol & Anti-Leakage Guarantees

1. **Zero Ground Truth in Client**:
   - The sealed key is loaded exclusively under `src/lib/server/` (`import "server-only"`).
   - Client API responses and signed session tokens NEVER contain `source_class`, `generator_id`, `original_filename`, `matched_pair_id`, or `is_attention_check`.
2. **Zero Acoustic-Tell UI**:
   - No waveform canvas, no spectrogram, no amplitude bars, no download link, and no filename exposure.
   - Uses a calm radial SVG chronometer ring driven solely by elapsed playback time, with an 80% gate threshold marker.
3. **Opaque Audio Streaming (`GET /api/stream/[itemId]`)**:
   - Strictly validates `^[a-z0-9_-]{6,64}$` and verifies the clip belongs to the caller's signed session queue.
   - Serves `Content-Type: audio/wav`, `Cache-Control: private, no-store`, clean RFC 7233 HTTP `Range` support, and strips `Content-Disposition`, `ETag`, and upstream storage headers when proxying from Cloudflare R2 / Hugging Face Hub (`BLIND_LISTEN_AUDIO_BASE_URL`).
4. **Balanced Session Sampler (`POST /api/session/start`)**:
   - Issues an `HMAC-SHA256` signed `httpOnly` session cookie (and optional Bearer token) with a shuffled queue targeting 20 clips (or max available pair-separated slots on smaller bundles).
   - Randomly jitters Real:Synthetic ratio within **`[40%, 60%]`** per session.
   - Enforces **strict matched-pair separation**: never serves both a real clip and its synthetic twin in the same single-stimulus session.
   - Each 20-clip evaluation embeds **two controls** (one high-consensus real recording and one procedural control) in positions 4–18.
   - Prioritizes least-rated items across sessions for balanced rater coverage ($R \ge 5$).
5. **Mandatory WebAudio Calibration + ≥80% Playback Gating**:
   - Pure WebAudio stereo reference pulse + Woods et al. (2017) 3AFC 200 Hz antiphase headphone check synthesized directly in the browser (no external files). Logs `headphone_check_passed` cleanly without blocking honest speaker users.
   - Discrete-bin listening tracker prevents scrubbing past audio without playing; both client UI and `POST /api/session/respond` enforce `playback_ratio >= 0.80` and `play_count >= 1`.
   - Zero per-clip feedback mid-session; `/complete` reveals aggregate accuracy **only** when `BLIND_LISTEN_MODE=practice` (never reveals per-item answers in any mode).
6. **Optional Matched-Pair 2AFC Mode (`/pairwise`)**:
   - Presents ecologically matched A vs. B clips in randomized order for criterion-free Bradley–Terry / Elo generator scoring, enforcing `>= 80%` listening on both clips before voting.

---

## Sealed key and attention controls

Choose one private source. Keep key bytes and credentials in server secrets, outside public files and client variables.

| Source | Configuration |
| --- | --- |
| Local file | Set `BLIND_LISTEN_KEY_PATH` to a JSONL or JSON file. With no source configured the app looks for `.demo-bundle/sealed_key.jsonl`. |
| Small inline key | Set `BLIND_LISTEN_KEY_JSON` to raw JSON, JSONL or base64 of the original bytes. JSON arrays and objects with an `items` array are supported. |
| Private origin | Use a signed HTTPS `BLIND_LISTEN_KEY_URL` or set `BLIND_LISTEN_KEY_URL_TOKEN` for bearer authentication. |
| Private Hugging Face dataset | Set `BLIND_LISTEN_KEY_HF_REPO=owner/dataset` and a read-only `BLIND_LISTEN_KEY_HF_TOKEN`. The loader reads `key_eval_public.jsonl` from the root of the dataset's `main` branch. |

Set `BLIND_LISTEN_KEY_SHA256` to the 64-digit hex digest of the primary key bytes, including trailing newlines, after base64 decoding and before merging controls. Use `shasum -a 256 key_eval_public.jsonl` to compute it. A mismatch blocks loading. Each warm instance caches the parsed corpus in memory. Rotate the URL or digest and redeploy to refresh a remote key.

When the sealed key contains only primary clips, point `BLIND_LISTEN_DIAGNOSTIC_KEY_PATH` to a local companion such as `diagnostic/manifest.jsonl`. The loader adds only attention controls. Provide distinct IDs for both roles, for example

```jsonl
{"item_id":"clip_bff3c2","source_class":"real","is_attention_check":true,"attention_role":"high_consensus_real"}
{"item_id":"clip_1e4bd7","source_class":"diagnostic_control","diagnostic_stratum":"procedural_anchor","is_attention_check":true}
```

If the diagnostic manifest contains only procedural anchors, supply an independently verified high-consensus real control in the private study key or a separate companion copy. Keep both controls unpaired. Single-stimulus evaluation stays unavailable until both roles are present. For deployments without local files, include the two control rows in the inline or remote key and calculate its digest after combining. Place all WAVs, including controls, under the same `BLIND_LISTEN_AUDIO_DIR` or `BLIND_LISTEN_AUDIO_BASE_URL` as `<item_id>.wav`. Use the combined reference key when scoring to check attention responses.

A standard session yields **18 scored trials**. Five ratings per clip require **>= 28 valid opt-in sessions** for the 100-clip pilot and **>= 84** for the 300-clip full study. These are lower bounds. Check per-clip coverage after exclusions and recruit additional listeners as needed.

---

## API Routes

| Route | Method | Description |
| --- | --- | --- |
| `/api/health` | `GET` | Readiness status (mode, corpus count, storage health — zero ground truth). |
| `/api/session/start` | `POST` | Validates consent/cohort/device/calibration; samples balanced queue; sets `httpOnly` signed cookie. |
| `/api/session/current` | `GET` | Restores current opaque clip queue and completion progress. |
| `/api/session/respond` | `POST` | Validates verdict (`1–6`), world-fidelity (`1–5`), cues, layers, note, and `>= 80%` playback gate; attaches `is_attention_check` server-side. |
| `/api/session/summary` | `GET` | Returns anonymous receipt code and completion telemetry (`practice_summary` strictly null in `eval` mode). |
| `/api/pairwise/start` | `POST` | Starts an optional matched-pair 2AFC session with randomized A/B positions. |
| `/api/pairwise/current` | `GET` | Restores active 2AFC session state. |
| `/api/pairwise/vote` | `POST` | Persists 2AFC choice after enforcing `>= 80%` playback on both Clip A and Clip B. |
| `/api/stream/[itemId]` | `GET` | Streams blind WAV audio with HTTP `Range` support and stripped headers. |
| `/api/admin/export` | `GET` | Bearer-authenticated opt-in export. Choose JSONL or JSON and responses, pairwise votes or sessions. |

---

## Research consent and export

Participation allows storing a session. The optional research-sharing checkbox starts unchecked for both listening modes. Session creation records `research_sharing_consent` (default false), the server-defined `consent_version`, and the UTC decision time in `consent_timestamp`. The admin endpoint exports responses, sessions and pairwise votes only for explicit opt-ins. Missing or older consent records are excluded. Review free-text notes for identifying details before distributing any export.

Set a strong `BLIND_LISTEN_ADMIN_TOKEN` (>= 16 characters) in your environment. If unset, `/api/admin/export` fails closed (`503`).

```bash
curl -sS \
  -H "Authorization: Bearer ${BLIND_LISTEN_ADMIN_TOKEN}" \
  "http://127.0.0.1:3002/api/admin/export?format=jsonl" \
  > human_responses.jsonl
```

Every response line has exactly 18 fields, conforms to `algophony-test-human-response.schema.json` and feeds directly into `algophony-bench score-human`.

---

## Storage Backends (`BLIND_LISTEN_STORAGE_MODE`)

- **`local`** (default): Atomic lockfile-guarded append-only NDJSON files in `BLIND_LISTEN_DATA_DIR` (`sessions.jsonl`, `responses.jsonl`, `pairwise_votes.jsonl`).
- **`supabase`**: PostgREST HTTP adapter using `SUPABASE_URL` + `SUPABASE_SERVICE_ROLE_KEY`. Apply all of [`sql/schema.sql`](./sql/schema.sql) in a single transaction. This also upgrades existing tables, enables RLS and restricts API access to the service role.
- **`d1`**: Cloudflare D1 HTTP API adapter using `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_D1_DATABASE_ID`, and `CLOUDFLARE_API_TOKEN`. For a new D1 database, run only the shared SQLite section. For an existing database, migrate the tables to the new definitions first, preserving old sessions with sharing disabled.

```bash
d1_schema="$(mktemp)"
sed '/^-- PostgreSQL only/,$d' sql/schema.sql > "$d1_schema"
npx wrangler d1 execute "$CLOUDFLARE_D1_DATABASE_ID" --file="$d1_schema"
rm "$d1_schema"
```

---

## Deployment

Production requires persistent, independent `BLIND_LISTEN_SESSION_SECRET` and `BLIND_LISTEN_RATER_SALT` values. Generate them once with `openssl rand -hex 32` and `openssl rand -hex 16` and store them across restarts and replicas. Choose Supabase or D1 for shared storage. Local storage requires `BLIND_LISTEN_ALLOW_LOCAL_PROD=true` in production and is intended for a single local Docker instance or smoke testing.

### Docker / Hugging Face Docker Space

```bash
docker build -t algophony-blind-listen .
docker run --rm -p 3000:3000 \
  -e BLIND_LISTEN_MODE=eval \
  -e BLIND_LISTEN_SESSION_SECRET \
  -e BLIND_LISTEN_RATER_SALT \
  -e BLIND_LISTEN_ALLOW_LOCAL_PROD=true \
  -e BLIND_LISTEN_KEY_PATH=/app/bundle/sealed_key.jsonl \
  -e BLIND_LISTEN_AUDIO_DIR=/app/bundle/audio \
  -e BLIND_LISTEN_DATA_DIR=/app/.data \
  -v /path/to/sealed-bundle:/app/bundle:ro \
  -v /path/to/persistent-data:/app/.data \
  algophony-blind-listen
```

For Hugging Face Docker Spaces, set `PORT=7860` and configure secrets in Space Settings (use `BLIND_LISTEN_AUDIO_BASE_URL` for R2/HF Hub audio and `BLIND_LISTEN_STORAGE_MODE=supabase` or `d1` for durable storage across Space restarts).

### Vercel and Cloudflare Workers

Use `apps/blind-listen` as the project root. Set runtime secrets for an inline or private remote key, use `BLIND_LISTEN_AUDIO_BASE_URL` with proxy delivery and set `BLIND_LISTEN_STORAGE_MODE=supabase` or `d1`. On Workers use a Next.js adapter with Node.js compatibility enabled. Check `/api/health` before opening a study.

---

## Verification

```bash
npm run lint
npm run typecheck
npm test
npm run build
```
